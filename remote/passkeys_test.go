package main

import (
	"bytes"
	"crypto/tls"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"tailscale.com/ipn/ipnstate"
	"testing"
)

// Use the same synthetic MagicDNS suffix as our local control server.
const testSite = "recorder." + "tail-scale.ts.net"

func TestPasskeyOptions(t *testing.T) {
	for _, op := range []string{"register", "login"} {
		a := operation{Op: op, User: "example", Handle: make([]byte, 32), Host: testSite}
		data, _ := json.Marshal(a)
		var out bytes.Buffer
		if err := verifyPasskey(bytes.NewReader(data), &out); err != nil {
			t.Fatal(err)
		}
		var result struct {
			Options struct {
				PublicKey struct {
					AuthenticatorSelection struct {
						UserVerification string
						ResidentKey      string
					}
					UserVerification string
					Challenge        string
				}
			}
			Session struct {
				Challenge        string
				UserVerification string
				RPID             string
			}
		}
		if err := json.Unmarshal(out.Bytes(), &result); err != nil {
			t.Fatal(err)
		}
		p, s := result.Options.PublicKey, result.Session
		if s.RPID != testSite || p.Challenge == "" || p.Challenge != s.Challenge || s.UserVerification != "required" {
			t.Fatal("invalid session")
		}
		if op == "register" && (p.AuthenticatorSelection.UserVerification != "required" || p.AuthenticatorSelection.ResidentKey != "required") {
			t.Fatal("non-discoverable or optional verification")
		}
		if op == "login" && p.UserVerification != "required" {
			t.Fatal("optional verification")
		}
	}
}

func TestPrivateOrigin(t *testing.T) {
	st := &ipnstate.Status{Self: &ipnstate.PeerStatus{DNSName: testSite + "."}, CurrentTailnet: &ipnstate.TailnetStatus{MagicDNSEnabled: true}, CertDomains: []string{testSite}}
	if certificateName(st) != testSite {
		t.Fatal("missing domain")
	}
	st.CertDomains = nil
	if certificateName(st) != "" {
		t.Fatal("missing certificate capability")
	}
	handler := secureOrigin(testSite, http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(204) }))
	for _, item := range []struct {
		host, sni string
		code      int
	}{
		{testSite, testSite, 204}, {"other.invalid", testSite, 421}, {testSite, "", 421},
	} {
		r := httptest.NewRequest("GET", "https://"+item.host+"/", nil)
		r.TLS = &tls.ConnectionState{ServerName: item.sni}
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		if w.Code != item.code {
			t.Fatal(w.Code)
		}
	}
}
