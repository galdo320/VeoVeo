package main

import (
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"math/big"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"sync/atomic"
	"testing"
	"time"
)

// Exercise the actual TCP 443 listener, SNI, request headers, opt-in and
// Unix hop between two isolated tsnet nodes. Never request a public cert.
func TestPrivateHTTPS(t *testing.T) {
	control := localControl(t, false)
	ctx, cancel := context.WithTimeout(t.Context(), 30*time.Second)
	defer cancel()
	viewer := newNode(t.TempDir())
	viewer.Hostname = "viewer"
	viewer.ControlURL = control.HTTPTestServer.URL
	defer viewer.Close()
	if _, err := viewer.Up(ctx); err != nil {
		t.Fatal(err)
	}
	nas := newNode(t.TempDir())
	nas.ControlURL = control.HTTPTestServer.URL
	defer nas.Close()
	if _, err := nas.Up(ctx); err != nil {
		t.Fatal(err)
	}
	addr, _ := nas.TailscaleIPs()
	endpoint := net.JoinHostPort(addr.String(), "443")
	ln, err := nas.Listen("tcp4", endpoint)
	if err != nil {
		t.Fatal(err)
	}
	defer ln.Close()
	dir, err := os.MkdirTemp("", "vv-")
	if err != nil {
		t.Fatal(err)
	}
	defer os.RemoveAll(dir)
	socket := filepath.Join(dir, "https.sock")
	local, err := net.Listen("unix", socket)
	if err != nil {
		t.Fatal(err)
	}
	defer local.Close()
	app := &http.Server{Handler: http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get(remoteHeader) != "1" || r.Host != testSite || r.Header.Get("Origin") != "https://"+testSite {
			w.WriteHeader(400)
			return
		}
		w.WriteHeader(204)
	})}
	go app.Serve(local)
	defer app.Close()

	pub, priv, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	template := &x509.Certificate{SerialNumber: big.NewInt(1), DNSNames: []string{testSite},
		NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(time.Hour)}
	der, err := x509.CreateCertificate(rand.Reader, template, template, pub, priv)
	if err != nil {
		t.Fatal(err)
	}
	cert, err := x509.ParseCertificate(der)
	if err != nil {
		t.Fatal(err)
	}
	roots := x509.NewCertPool()
	roots.AddCert(cert)
	var count atomic.Int32
	proxy := secureProxy(ctx, ln, testSite, socket, addr, &activity{}, func(*tls.ClientHelloInfo) (*tls.Certificate, error) {
		count.Add(1)
		return &tls.Certificate{Certificate: [][]byte{der}, PrivateKey: priv}, nil
	})
	defer proxy.stop()
	client := http.Client{Timeout: 6 * time.Second, Transport: &http.Transport{
		TLSClientConfig:   &tls.Config{RootCAs: roots, MinVersion: tls.VersionTLS12},
		DisableKeepAlives: true,
		DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
			return viewer.Dial(ctx, "tcp", endpoint)
		},
	}}
	request := func(ok bool) {
		t.Helper()
		req, err := http.NewRequestWithContext(ctx, "POST", "https://"+testSite+"/api/passkeys", nil)
		if err != nil {
			t.Fatal(err)
		}
		req.Header.Set("Origin", "https://"+testSite)
		resp, err := client.Do(req)
		if err != nil {
			if ok {
				t.Fatal(err)
			}
			return
		}
		defer resp.Body.Close()
		if !ok || resp.StatusCode != 204 || resp.Header.Get("X-Frame-Options") != "DENY" {
			t.Fatalf("unexpected HTTPS response %d", resp.StatusCode)
		}
	}
	request(false)
	file := filepath.Join(dir, "https-host")
	if err := os.WriteFile(file, []byte(testSite), 0600); err != nil {
		t.Fatal(err)
	}
	request(true)
	if err := os.Remove(file); err != nil {
		t.Fatal(err)
	}
	request(false)
	if count.Load() != 1 {
		t.Fatal("certificate provider must only be called for approved connections")
	}
}
