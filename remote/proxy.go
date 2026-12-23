package main

import (
	"context"
	"errors"
	"io"
	"log"
	"net"
	"net/http"
	"net/http/httputil"
	"net/netip"
	"regexp"
	"strings"
	"sync"
	"time"

	"tailscale.com/net/tsaddr"
)

const (
	remoteHeader = "X-VeoVeo-Remote"
	iceHeader    = "X-VeoVeo-Tailnet-IPv4"
)

var rtcPath = regexp.MustCompile("^/api/cameras/[a-z0-9_-]{1,32}/webrtc$")

// Both listeners come from the same authenticated tsnet node. They are never
// opened on a host interface. Stop both if either listener fails.
func serveProxy(ctx context.Context, panel net.Listener, media net.PacketConn, ip netip.Addr, viewers *activity) error {
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	done := make(chan error, 2)
	go func() { done <- servePanel(ctx, panel, ip, viewers) }()
	go func() { done <- serveMedia(ctx, media, viewers) }()
	err := <-done
	cancel()
	return errors.Join(err, <-done)
}

// tsnet enforces the tailnet policy. Exclude forwarded subnet sources too.
func tailnetIPv4(ip netip.Addr) bool {
	return tsaddr.IsTailscaleIPv4(ip) && ip != tsaddr.TailscaleServiceIP()
}

func servePanel(ctx context.Context, ln net.Listener, ip netip.Addr, viewers *activity) error {
	return serveOrigin(ctx, ln, ip, viewers, "", "")
}

func serveOrigin(ctx context.Context, ln net.Listener, ip netip.Addr, viewers *activity, name, socket string) error {
	if !tailnetIPv4(ip) {
		ln.Close()
		return errors.New("missing tailnet address")
	}
	transport := &http.Transport{
		Proxy:                 nil,
		DialContext:           (&net.Dialer{Timeout: 4 * time.Second}).DialContext,
		MaxConnsPerHost:       64,
		MaxIdleConnsPerHost:   16,
		IdleConnTimeout:       25 * time.Second,
		ResponseHeaderTimeout: 60 * time.Second,
		DisableCompression:    true,
	}
	defer transport.CloseIdleConnections()
	handler := panelHandler(ip, transport)
	if name != "" {
		transport.DialContext = func(ctx context.Context, _, _ string) (net.Conn, error) {
			return (&net.Dialer{Timeout: 4 * time.Second}).DialContext(ctx, "unix", socket)
		}
		handler = secureOrigin(name, handler)
	}
	server := &http.Server{
		Handler:           handler,
		ConnState:         viewers.connState,
		BaseContext:       func(net.Listener) context.Context { return ctx },
		MaxHeaderBytes:    32 << 10,
		ReadHeaderTimeout: 8 * time.Second,
		ReadTimeout:       30 * time.Second,
		WriteTimeout:      5 * time.Minute,
		IdleTimeout:       90 * time.Second,
		ErrorLog:          log.New(io.Discard, "", 0),
	}
	stop := context.AfterFunc(ctx, func() { server.Close() })
	defer stop()
	err := server.Serve(ln)
	server.Close()
	if ctx.Err() != nil {
		return nil
	}
	return err
}

func panelHandler(ip netip.Addr, transport http.RoundTripper) http.Handler {
	proxy := &httputil.ReverseProxy{
		Transport: transport,
		ErrorLog:  log.New(io.Discard, "", 0),
		Rewrite: func(req *httputil.ProxyRequest) {
			// Preserve Host, Origin, cookies and Range for VeoVeo's own checks.
			// The next hop is always the web worker in our network namespace.
			req.Out.URL.Scheme = "http"
			req.Out.URL.Host = "127.0.0.1:8099"
			req.Out.Host = req.In.Host
			h := req.Out.Header
			for name := range h {
				if strings.HasPrefix(strings.ToLower(name), "x-forwarded-") {
					delete(h, name)
				}
			}
			h.Del("Forwarded")
			h.Del("X-Real-IP")
			h.Del("X-VeoVeo-Startup")
			h.Del(iceHeader)
			h.Set(remoteHeader, "1")
		},
		ModifyResponse: func(resp *http.Response) error {
			resp.Header.Del(iceHeader)
			if rtcPath.MatchString(resp.Request.URL.Path) {
				resp.Header.Set(iceHeader, ip.String())
			}
			return nil
		},
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		peer, err := netip.ParseAddrPort(r.RemoteAddr)
		if err != nil || !tailnetIPv4(peer.Addr().Unmap()) || peer.Port() == 0 {
			w.WriteHeader(http.StatusForbidden)
			return
		}
		if !strings.HasPrefix(r.RequestURI, "/") || strings.HasPrefix(r.RequestURI, "//") ||
			r.Method == http.MethodConnect || r.Header.Get("Upgrade") != "" {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		if strings.HasPrefix(r.URL.Path, "/api/tailscale") &&
			(r.URL.Path != "/api/tailscale" || r.Method != http.MethodGet) {
			w.WriteHeader(http.StatusForbidden)
			return
		}
		// The application reads JSON bodies using Content-Length.
		if r.ContentLength < 0 {
			w.WriteHeader(http.StatusLengthRequired)
			return
		}
		proxy.ServeHTTP(w, r)
	})
}

func serveMedia(ctx context.Context, conn net.PacketConn, viewers *activity) error {
	dst := &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1), Port: 8189}
	return relayMedia(ctx, conn, dst, 64, 90*time.Second, viewers)
}

// One connected loopback socket per source IP and port. The four simultaneous
// cameras of one phone each keep their own ICE and SRTP return path.
func relayMedia(ctx context.Context, conn net.PacketConn, dst *net.UDPAddr, limit int, idle time.Duration, viewers *activity) error {
	type peer struct {
		socket *net.UDPConn
		seen   time.Time
	}
	peers := make(map[netip.AddrPort]peer)
	var replies sync.WaitGroup
	closeConn := sync.OnceFunc(func() {
		conn.SetDeadline(time.Now())
		conn.Close()
	})
	stop := context.AfterFunc(ctx, closeConn)
	defer func() {
		stop()
		closeConn()
		for _, p := range peers {
			p.socket.Close()
		}
		replies.Wait()
	}()

	var sweep time.Time
	buf := make([]byte, 65535)
	for ctx.Err() == nil {
		now := time.Now()
		if !now.Before(sweep) {
			for key, p := range peers {
				if now.Sub(p.seen) >= idle {
					p.socket.Close()
					delete(peers, key)
				}
			}
			sweep = now.Add(min(time.Second, idle))
			if err := conn.SetReadDeadline(sweep); err != nil {
				if ctx.Err() != nil {
					break
				}
				return err
			}
		}
		n, from, err := conn.ReadFrom(buf)
		if err != nil {
			if ctx.Err() != nil {
				break
			}
			if ne, ok := err.(net.Error); ok && ne.Timeout() {
				continue
			}
			return err
		}
		addr, ok := from.(*net.UDPAddr)
		if !ok || n == 0 || addr.Port < 1 || addr.Port > 65535 {
			continue
		}
		key := addr.AddrPort()
		key = netip.AddrPortFrom(key.Addr().Unmap(), key.Port())
		if !tailnetIPv4(key.Addr()) {
			continue
		}
		p, exists := peers[key]
		if !exists {
			if len(peers) >= limit {
				continue
			}
			socket, err := net.DialUDP("udp4", nil, dst)
			if err != nil {
				continue
			}
			// MediaMTX can deliver a keyframe in a short burst.
			socket.SetReadBuffer(2 << 20)
			p.socket = socket
			to := net.UDPAddrFromAddrPort(key)
			replies.Go(func() {
				defer socket.Close()
				frame := make([]byte, 65535)
				for {
					length, err := socket.Read(frame)
					if err != nil {
						return
					}
					if !viewers.beginPacket() {
						return
					}
					// Never queue stale frames for retransmission.
					conn.WriteTo(frame[:length], to)
					viewers.endPacket()
				}
			})
		}
		if !viewers.beginPacket() {
			return nil
		}
		_, err = p.socket.Write(buf[:n])
		viewers.endPacket()
		if err != nil {
			p.socket.Close()
			delete(peers, key)
			continue
		}
		p.seen = time.Now()
		peers[key] = p
	}
	return nil
}
