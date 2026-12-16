// VeoVeo's private Tailscale node runs only while the web worker keeps its
// input pipe open. There is no host interface or system daemon dependency.
package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"log"
	"net"
	"net/netip"
	"os"
	"os/signal"
	"path/filepath"
	"regexp"
	"syscall"
	"time"

	"tailscale.com/ipn/ipnstate"
	"tailscale.com/tsnet"
)

type event struct {
	State string `json:"state"`
	URL   string `json:"url,omitempty"`
	IP    string `json:"ip,omitempty"`
}

var loginURL = regexp.MustCompile("^https://login[.]tailscale[.]com/a/[A-Za-z0-9_-]{1,256}$")

// The login URL is a short-lived enrollment capability. Only the private
// supervisor pipe receives it, and only while the device needs login.
func statusEvent(st *ipnstate.Status) event {
	if st == nil {
		return event{State: "offline"}
	}
	switch st.BackendState {
	case "NeedsLogin", "Starting", "NoState":
		if loginURL.MatchString(st.AuthURL) {
			return event{State: "login", URL: st.AuthURL}
		}
		return event{State: "starting"}
	case "NeedsMachineAuth":
		return event{State: "approval"}
	case "Running":
		for _, ip := range st.TailscaleIPs {
			if tailnetIPv4(ip) {
				return event{State: "online", IP: ip.String()}
			}
		}
	}
	return event{State: "offline"}
}

func privateDir(path string) bool {
	if !filepath.IsAbs(path) || filepath.Clean(path) != path || path == "/" {
		return false
	}
	if err := os.Mkdir(path, 0700); err != nil && !os.IsExist(err) {
		return false
	}
	info, err := os.Lstat(path)
	if err != nil || !info.IsDir() || info.Mode().Perm() != 0700 {
		return false
	}
	st, ok := info.Sys().(*syscall.Stat_t)
	return ok && st.Uid == uint32(os.Geteuid())
}

// Accept no ambient login tokens, custom coordinators or debug settings.
// Enrollment is always interactive, with persistent state in this node's Dir.
func newNode(path string) *tsnet.Server {
	discard := func(string, ...any) {}
	return &tsnet.Server{Dir: path, Hostname: "veoveo", UserLogf: discard, Logf: discard}
}

type tailnet interface {
	Listen(string, string) (net.Listener, error)
	ListenPacket(string, string) (net.PacketConn, error)
}

type activeProxy struct {
	cancel context.CancelFunc
	done   chan error
}

func bind(ctx context.Context, server tailnet, ip netip.Addr) (activeProxy, error) {
	if !tailnetIPv4(ip) {
		return activeProxy{}, errors.New("no tailnet IPv4 address")
	}
	panel, err := server.Listen("tcp4", netip.AddrPortFrom(ip, 8099).String())
	if err != nil {
		return activeProxy{}, err
	}
	media, err := server.ListenPacket("udp4", netip.AddrPortFrom(ip, 8189).String())
	if err != nil {
		panel.Close()
		return activeProxy{}, err
	}
	child, cancel := context.WithCancel(ctx)
	p := activeProxy{cancel: cancel, done: make(chan error, 1)}
	go func() {
		defer close(p.done)
		p.done <- serveProxy(child, panel, media, ip)
	}()
	return p, nil
}

func (p *activeProxy) stop() {
	if p.done != nil {
		p.cancel()
		<-p.done
		*p = activeProxy{}
	}
}

func run(ctx context.Context, server *tsnet.Server, out *json.Encoder) error {
	current := event{State: "starting"}
	if err := out.Encode(current); err != nil {
		return err
	}
	lc, err := server.LocalClient()
	if err != nil {
		return err
	}
	defer server.Close()
	var proxy activeProxy
	defer proxy.stop()
	var pending time.Time
	for {
		probe, cancel := context.WithTimeout(ctx, 4*time.Second)
		st, err := lc.StatusWithoutPeers(probe)
		cancel()
		if ctx.Err() != nil {
			return nil
		}
		if err != nil {
			st = nil
		}
		// tsnet starts login at boot. Also handle a transition to NeedsLogin
		// later, e.g. after the node key expires.
		if st != nil && st.BackendState == "NeedsLogin" && st.AuthURL == "" {
			if pending.IsZero() {
				pending = time.Now().Add(5 * time.Second)
			} else if time.Now().After(pending) {
				deadline, cancel := context.WithTimeout(ctx, 4*time.Second)
				_ = lc.StartLoginInteractive(deadline)
				cancel()
				pending = time.Now().Add(time.Minute)
			}
		} else {
			pending = time.Time{}
		}
		next := statusEvent(st)
		if next != current {
			proxy.stop()
			if next.State == "online" {
				proxy, err = bind(ctx, server, netip.MustParseAddr(next.IP))
				if err != nil {
					return err
				}
			}
			if err := out.Encode(next); err != nil {
				return err
			}
			current = next
		}
		interval := time.Second
		if current.State == "online" {
			interval = 5 * time.Second
		}
		select {
		case <-ctx.Done():
			return nil
		case <-proxy.done:
			if ctx.Err() == nil {
				return errors.New("remote service stopped")
			}
			return nil
		case <-time.After(interval):
		}
	}
}

func main() {
	log.SetOutput(io.Discard)
	os.Clearenv()
	syscall.Umask(0077)
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	go func() {
		_, _ = io.Copy(io.Discard, os.Stdin)
		cancel()
	}()
	out := json.NewEncoder(os.Stdout)
	if len(os.Args) == 3 && os.Args[1] == "--state" && privateDir(os.Args[2]) {
		if run(ctx, newNode(os.Args[2]), out) == nil || ctx.Err() != nil {
			return
		}
	}
	_ = out.Encode(event{State: "error"})
	os.Exit(1)
}
