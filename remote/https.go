package main

import (
	"context"
	"crypto/tls"
	"net"
	"net/http"
	"net/netip"
	"os"
	"path/filepath"
	"strings"

	"tailscale.com/ipn/ipnstate"
)

// Use exactly the node's own certifiable name, never a Host header, a
// submitted relying party ID, a wildcard or another device on the tailnet.
func certificateName(st *ipnstate.Status) string {
	if st == nil || st.Self == nil || st.CurrentTailnet == nil || !st.CurrentTailnet.MagicDNSEnabled {
		return ""
	}
	name := strings.TrimSuffix(st.Self.DNSName, ".")
	if nodeDNS.MatchString(name) {
		for _, domain := range st.CertDomains {
			if domain == name {
				return name
			}
		}
	}
	return ""
}

func approved(socket, domain string) bool {
	consent := filepath.Join(filepath.Dir(socket), "https-host")
	info, err := os.Lstat(consent)
	if err != nil || info.Mode() != 0600 || info.Size() != int64(len(domain)) {
		return false
	}
	raw, err := os.ReadFile(consent)
	if err != nil || string(raw) != domain {
		return false
	}
	s, err := os.Lstat(socket)
	return err == nil && s.Mode()&os.ModeSocket != 0
}

func secureOrigin(name string, next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.TLS == nil || r.TLS.ServerName != name || r.Host != name {
			w.WriteHeader(http.StatusMisdirectedRequest)
			return
		}
		w.Header().Set("X-Frame-Options", "DENY")
		w.Header().Set("Referrer-Policy", "no-referrer")
		w.Header().Set("Permissions-Policy", "publickey-credentials-get=(self), publickey-credentials-create=(self)")
		next.ServeHTTP(w, r)
	})
}

func secureProxy(ctx context.Context, ln net.Listener, domain, socket string, ip netip.Addr, viewers *activity,
	get func(*tls.ClientHelloInfo) (*tls.Certificate, error)) activeProxy {
	child, cancel := context.WithCancel(ctx)
	done := make(chan error, 1)
	cfg := &tls.Config{MinVersion: tls.VersionTLS12, GetCertificate: func(hello *tls.ClientHelloInfo) (*tls.Certificate, error) {
		if hello.ServerName != domain || !approved(socket, domain) {
			return nil, denied
		}
		return get(hello)
	}}
	go func() { done <- serveOrigin(child, tls.NewListener(ln, cfg), ip, viewers, domain, socket) }()
	return activeProxy{cancel: cancel, done: done}
}
