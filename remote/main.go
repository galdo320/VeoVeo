// VeoVeo's private Tailscale node runs only while the web worker keeps its
// input pipe open. There is no host interface or system daemon dependency.
package main

import (
	"bufio"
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
	"runtime/debug"
	"strings"
	"syscall"
	"time"

	"tailscale.com/ipn/ipnstate"
	"tailscale.com/tsnet"
)

type event struct {
	DNS   string `json:"dns,omitempty"`
	HTTPS bool   `json:"https,omitempty"`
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

func bind(ctx context.Context, server tailnet, ip netip.Addr, viewers *activity) (activeProxy, error) {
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
		p.done <- serveProxy(child, panel, media, ip, viewers)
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

// Only the supervisor's input pipe accepts a drain request. EOF remains
// the unconditional shutdown signal, including for older supervisors.
func readCommands(ctx context.Context, in io.Reader, requests chan<- struct{}, cancel context.CancelFunc) {
	defer cancel()
	scanner := bufio.NewScanner(in)
	for scanner.Scan() {
		if scanner.Text() == "drain" {
			select {
			case requests <- struct{}{}:
			case <-ctx.Done():
				return
			}
		}
	}
}

func supervise(ctx context.Context, server *tsnet.Server, out *json.Encoder, requests <-chan struct{}) error {
	viewers := &activity{}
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
	var secure activeProxy
	defer secure.stop()
	socket := filepath.Join(filepath.Dir(server.Dir), "https.sock")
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
		if next.State == "online" {
			next.DNS = certificateName(st)
		}
		if current.IP != next.IP || current.DNS != next.DNS {
			secure.stop()
		}
		if next.State != current.State || next.IP != current.IP || next.URL != current.URL {
			proxy.stop()
			if next.State == "online" {
				proxy, err = bind(ctx, server, netip.MustParseAddr(next.IP), viewers)
				if err != nil {
					return err
				}
			}
		}
		if next.DNS != "" && approved(socket, next.DNS) {
			if secure.done == nil {
				ip := netip.MustParseAddr(next.IP)
				listener, listenErr := server.Listen("tcp4", netip.AddrPortFrom(ip, 443).String())
				if listenErr == nil {
					secure = secureProxy(ctx, listener, next.DNS, socket, ip, viewers, lc.GetCertificate)
				}
			}
			next.HTTPS = secure.done != nil
		} else {
			secure.stop()
		}
		if next != current {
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
		case <-requests:
			if current.State == "online" && viewers.drain() {
				proxy.stop()
				return out.Encode(event{State: "drained"})
			}
			if err := out.Encode(event{State: "busy"}); err != nil {
				return err
			}
		case <-secure.done:
			secure.cancel()
			secure = activeProxy{}
		case <-proxy.done:
			proxy.cancel()
			proxy = activeProxy{}
			if ctx.Err() == nil {
				return errors.New("remote service stopped")
			}
			return nil
		case <-time.After(interval):
		}
	}
}

var stableVersion = regexp.MustCompile("^v[0-9]+[.][0-9]+[.][0-9]+$")

// Report the module that was actually linked, never a build argument.
func linkedVersion() string {
	if info, ok := debug.ReadBuildInfo(); ok {
		for _, mod := range info.Deps {
			if mod.Path == "tailscale.com" && mod.Replace == nil && stableVersion.MatchString(mod.Version) {
				return strings.TrimPrefix(mod.Version, "v")
			}
		}
	}
	return ""
}

// Platform and protocol check only. Do not start a node or touch its state.
func selfTest() bool {
	v := &activity{}
	ip := netip.MustParseAddr("100.64.1.2")
	st := &ipnstate.Status{BackendState: "Running", TailscaleIPs: []netip.Addr{ip}}
	return linkedVersion() != "" && statusEvent(st) == (event{State: "online", IP: ip.String()}) &&
		!tailnetIPv4(netip.MustParseAddr("127.0.0.1")) && v.drain() && !v.beginPacket()
}

func main() {
	log.SetOutput(io.Discard)
	os.Clearenv()
	syscall.Umask(0077)
	out := json.NewEncoder(os.Stdout)
	if len(os.Args) == 2 {
		switch os.Args[1] {
		case "--passkeys":
			if verifyPasskey(os.Stdin, os.Stdout) == nil {
				return
			}
			os.Exit(1)
		case "--version":
			if version := linkedVersion(); version != "" {
				io.WriteString(os.Stdout, version+"\n")
				return
			}
		case "--self-test":
			if selfTest() && out.Encode(event{State: "ok"}) == nil {
				return
			}
		}
	}
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	requests := make(chan struct{})
	go readCommands(ctx, os.Stdin, requests, cancel)
	if len(os.Args) == 3 && os.Args[1] == "--state" && privateDir(os.Args[2]) {
		if supervise(ctx, newNode(os.Args[2]), out, requests) == nil || ctx.Err() != nil {
			return
		}
	}
	_ = out.Encode(event{State: "error"})
	os.Exit(1)
}
