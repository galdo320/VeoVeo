package main

import (
	"context"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"strings"
	"testing"
	"time"
)

type webWorker func(*http.Request) (*http.Response, error)

func (f webWorker) RoundTrip(req *http.Request) (*http.Response, error) {
	return f(req)
}

func TestPanelRelay(t *testing.T) {
	node := netip.MustParseAddr("100.87.0.10")
	for _, tt := range []struct {
		method, path string
		status       int
		ice          bool
	}{
		{"POST", "/api/login", 200, false},
		{"POST", "/api/cameras/entry-1/webrtc", 200, true},
		{"GET", "/api/state", 401, false},
		{"GET", "/api/tailscale", 200, false},
		{"GET", "/live/entry/file.m3u8?ts=9", 200, false},
		{"GET", "/recordings/entry/clip.mp4", 206, false},
	} {
		t.Run(tt.path, func(t *testing.T) {
			req := httptest.NewRequest(tt.method, tt.path, nil)
			req.RemoteAddr = "100.87.0.11:51780"
			req.Host = "veoveo:8099"
			req.Header.Set("Origin", "http://"+req.Host)
			req.Header.Set("Cookie", "sample=1")
			req.Header.Set("Range", "bytes=3-6")
			scrub := []string{"X-Forwarded-For", "X-Forwarded-Proto", "X-Forwarded-Host", "X-Forwarded-Port",
				"X-Real-IP", "Forwarded", "X-VeoVeo-Startup", iceHeader}
			for _, header := range scrub {
				req.Header.Set(header, "ignored")
			}
			handler := panelHandler(node, webWorker(func(out *http.Request) (*http.Response, error) {
				if out.URL.String() != "http://127.0.0.1:8099"+tt.path || out.Host != req.Host || out.Method != tt.method {
					t.Fatal("unexpected upstream target")
				}
				if out.Header.Get(remoteHeader) != "1" {
					t.Fatal("missing remote marker")
				}
				for _, header := range scrub {
					if out.Header.Get(header) != "" {
						t.Errorf("unexpected %s header", header)
					}
				}
				for _, header := range []string{"Origin", "Cookie", "Range"} {
					if req.Header.Get(header) != out.Header.Get(header) {
						t.Errorf("%s changed", header)
					}
				}
				resp := httptest.NewRecorder()
				resp.Header().Set("Content-Range", "bytes 3-6/8")
				resp.Header().Set("Set-Cookie", "sample=2")
				resp.Header().Set(iceHeader, "ignored")
				resp.WriteHeader(tt.status)
				io.WriteString(resp, "data")
				result := resp.Result()
				result.Request = out
				return result, nil
			}))
			resp := httptest.NewRecorder()
			handler.ServeHTTP(resp, req)
			if resp.Code != tt.status || resp.Body.String() != "data" || resp.Header().Get("Set-Cookie") != "sample=2" ||
				resp.Header().Get("Content-Range") != "bytes 3-6/8" {
				t.Fatal("status, body, cookie or range changed")
			}
			want := ""
			if tt.ice {
				want = node.String()
			}
			if resp.Header().Get(iceHeader) != want {
				t.Fatal("unexpected WebRTC address")
			}
		})
	}
}

func TestRemoteSettingsStayLocal(t *testing.T) {
	handler := panelHandler(netip.MustParseAddr("100.87.0.10"), webWorker(func(*http.Request) (*http.Response, error) {
		t.Fatal("unexpected upstream request")
		return nil, nil
	}))
	for _, tc := range []struct {
		method, path, peer string
	}{
		{"POST", "/api/tailscale", "100.87.0.11:51600"},
		{"GET", "/api/tailscale/authorize", "100.87.0.11:51600"},
		{"GET", "/", "192.168.20.11:51600"},
		{"GET", "/", "127.0.0.1:51600"},
	} {
		req := httptest.NewRequest(tc.method, tc.path, nil)
		req.RemoteAddr = tc.peer
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, req)
		if rec.Code != http.StatusForbidden {
			t.Fatalf("%s %s = %d", tc.method, tc.path, rec.Code)
		}
	}
}

// A local socket pair exercises the real datagram return path. Only the
// simulated phone's address is mapped into the tailnet range.
type testTailnet struct {
	*net.UDPConn
	phone net.IP
}

func (t testTailnet) ReadFrom(b []byte) (int, net.Addr, error) {
	n, src, err := t.ReadFromUDP(b)
	if err == nil && src.IP.IsLoopback() && !strings.HasPrefix(string(b[:n]), "local") {
		src.IP = t.phone
	}
	return n, src, err
}

func (t testTailnet) WriteTo(b []byte, addr net.Addr) (int, error) {
	dst := addr.(*net.UDPAddr)
	if !t.phone.Equal(dst.IP) {
		return 0, net.ErrClosed
	}
	return t.WriteToUDP(b, &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1), Port: dst.Port})
}

func udpTestSocket(t *testing.T) *net.UDPConn {
	t.Helper()
	c, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { c.Close() })
	return c
}

func requireRelayStopped(t *testing.T, done <-chan error) {
	t.Helper()
	select {
	case err := <-done:
		if err != nil {
			t.Fatal(err)
		}
	case <-time.After(3 * time.Second):
		t.Fatal("proxy did not stop")
	}
}

func TestMediaRelay(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	edge := testTailnet{udpTestSocket(t), net.IPv4(100, 87, 0, 11)}
	mtx := udpTestSocket(t)
	viewers := &activity{}
	done := make(chan error, 1)
	go func() {
		done <- relayMedia(ctx, edge, mtx.LocalAddr().(*net.UDPAddr), 4, 400*time.Millisecond, viewers)
	}()
	read := func(c *net.UDPConn) (string, *net.UDPAddr) {
		t.Helper()
		buf := make([]byte, 64)
		c.SetReadDeadline(time.Now().Add(2 * time.Second))
		n, addr, err := c.ReadFromUDP(buf)
		if err != nil {
			t.Fatal(err)
		}
		return string(buf[:n]), addr
	}
	send := func(c *net.UDPConn, to net.Addr, message string) {
		t.Helper()
		if _, err := c.WriteTo([]byte(message), to); err != nil {
			t.Fatal(err)
		}
	}
	extra := udpTestSocket(t)
	send(extra, edge.LocalAddr(), "local")
	phones := make(map[string]*net.UDPConn)
	paths := make(map[string]*net.UDPAddr)
	for _, name := range []string{"one", "two", "three", "four"} {
		phones[name] = udpTestSocket(t)
		send(phones[name], edge.LocalAddr(), name)
	}
	for range phones {
		msg, addr := read(mtx)
		if phones[msg] == nil || paths[msg] != nil || !addr.IP.IsLoopback() {
			t.Fatal("expected four separate peers")
		}
		paths[msg] = addr
	}
	if viewers.drain() {
		t.Fatal("ignored recent traffic to media server")
	}
	expireActivity(viewers)
	for name, addr := range paths {
		send(mtx, addr, name)
	}
	for name, phone := range phones {
		msg, addr := read(phone)
		if msg != name || addr.String() != edge.LocalAddr().String() {
			t.Fatal("datagram reached the wrong peer")
		}
	}
	if viewers.drain() {
		t.Fatal("ignored media flowing to the viewer")
	}
	send(extra, edge.LocalAddr(), "full")
	mtx.SetReadDeadline(time.Now().Add(70 * time.Millisecond))
	if _, _, err := mtx.ReadFromUDP(make([]byte, 10)); err == nil {
		t.Fatal("peer limit not enforced")
	}
	// Allow an idle interval and the following sweep before using the slot.
	time.Sleep(850 * time.Millisecond)
	send(extra, edge.LocalAddr(), "new")
	if msg, _ := read(mtx); msg != "new" {
		t.Fatal("expected an idle slot to be released")
	}
	cancel()
	requireRelayStopped(t, done)
}

func TestProxyStop(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	panel, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	media := udpTestSocket(t)
	done := make(chan error, 1)
	go func() { done <- serveProxy(ctx, panel, media, netip.MustParseAddr("100.87.0.10"), &activity{}) }()
	cancel()
	requireRelayStopped(t, done)
	if err := panel.Close(); err == nil {
		t.Fatal("panel still open")
	}
	if err := media.Close(); err == nil {
		t.Fatal("media still open")
	}
}
