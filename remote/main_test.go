package main

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"os"
	"path/filepath"
	"testing"
	"time"

	"tailscale.com/derp/derpserver"
	"tailscale.com/ipn/ipnstate"
	"tailscale.com/net/netns"
	"tailscale.com/net/stun/stuntest"
	"tailscale.com/tailcfg"
	"tailscale.com/tstest/integration/testcontrol"
	"tailscale.com/types/key"
	"tailscale.com/types/logger"
)

func TestStatus(t *testing.T) {
	const good = "https://login.tailscale.com/a/test-local"
	st := &ipnstate.Status{BackendState: "NeedsLogin", AuthURL: good}
	if statusEvent(st) != (event{State: "login", URL: good}) {
		t.Fatal("valid interactive enrollment missing")
	}
	for _, invalid := range []string{"http://login.tailscale.com/a/test", "https://example.com/a/test", good + "?x=1", good + "/more", good + "\n"} {
		st.AuthURL = invalid
		if statusEvent(st) != (event{State: "starting"}) {
			t.Fatal("unexpected login destination accepted")
		}
	}
	st.AuthURL = good
	st.TailscaleIPs = []netip.Addr{netip.MustParseAddr("192.168.1.2"), netip.MustParseAddr("100.100.100.100"), netip.MustParseAddr("fd00::2")}
	for backend, want := range map[string]string{"NeedsMachineAuth": "approval", "Running": "offline", "Stopped": "offline"} {
		st.BackendState = backend
		if statusEvent(st) != (event{State: want}) {
			t.Fatalf("unexpected status or leaked URL for %s", backend)
		}
	}
	st.BackendState = "Running"
	st.TailscaleIPs = append(st.TailscaleIPs, netip.MustParseAddr("100.64.1.2"))
	if statusEvent(st) != (event{State: "online", IP: "100.64.1.2"}) {
		t.Fatal("unexpected online state")
	}
	if statusEvent(nil) != (event{State: "offline"}) {
		t.Fatal("unknown state cannot stay online")
	}
}

func TestPrivateState(t *testing.T) {
	temp := t.TempDir()
	dir := filepath.Join(temp, "state")
	if !privateDir(dir) || !privateDir(dir) {
		t.Fatal("missing private state storage")
	}
	link := filepath.Join(temp, "link")
	if err := os.Symlink(dir, link); err != nil {
		t.Fatal(err)
	}
	for _, bad := range []string{"", ".", "/", dir + "/..", link} {
		if privateDir(bad) {
			t.Fatal("unsafe state directory accepted")
		}
	}
	if err := os.Chmod(dir, 0755); err != nil {
		t.Fatal(err)
	}
	if privateDir(dir) {
		t.Fatal("non-private state accepted")
	}
}

func TestLocalTailnet(t *testing.T) {
	exerciseTailnet(t, nil)
}

// Two real tsnet nodes join a disposable local test control server. Only
// loopback fakes occupy the panel and media ports. Never contact an existing
// application or enroll a real device when running this test.
func exerciseTailnet(t *testing.T, transfer func([4]net.Conn)) {
	t.Helper()
	control := localControl(t, false)
	panel, err := net.Listen("tcp4", "127.0.0.1:8099")
	if err != nil {
		if os.Getenv("CI") == "true" {
			t.Fatal("loopback TCP 8099 required for release tests", err)
		}
		t.Skip("loopback TCP 8099 unavailable")
	}
	defer panel.Close()
	media, err := net.ListenPacket("udp4", "127.0.0.1:8189")
	if err != nil {
		if os.Getenv("CI") == "true" {
			t.Fatal("loopback UDP 8189 required for release tests", err)
		}
		t.Skip("loopback UDP 8189 unavailable")
	}
	defer media.Close()
	local := &http.Server{Handler: http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get(remoteHeader) != "1" {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		w.WriteHeader(http.StatusNoContent)
	})}
	go local.Serve(panel)
	defer local.Close()
	go func() {
		frame := make([]byte, 2048)
		for {
			n, peer, err := media.ReadFrom(frame)
			if err != nil {
				return
			}
			media.WriteTo(frame[:n], peer)
		}
	}()

	ctx, cancel := context.WithTimeout(t.Context(), 30*time.Second)
	defer cancel()
	viewer := newNode(t.TempDir())
	viewer.Hostname = "viewer"
	viewer.ControlURL = control.HTTPTestServer.URL
	if _, err := viewer.Up(ctx); err != nil {
		t.Fatal("viewer startup failed", err)
	}
	defer viewer.Close()
	nas := newNode(t.TempDir())
	nas.ControlURL = control.HTTPTestServer.URL
	r, w := io.Pipe()
	defer r.Close()
	done := make(chan error, 1)
	requests := make(chan struct{})
	go func() {
		done <- supervise(ctx, nas, json.NewEncoder(w), requests)
		w.Close()
	}()
	var ip string
	dec := json.NewDecoder(r)
	for ip == "" {
		var msg event
		if err := dec.Decode(&msg); err != nil {
			t.Fatal("local server did not start", err, <-done)
		}
		if msg.State == "online" {
			ip = msg.IP
		}
	}

	client := http.Client{Transport: &http.Transport{DialContext: viewer.Dial, DisableKeepAlives: true}, Timeout: 8 * time.Second}
	resp, err := client.Get("http://" + ip + ":8099/api/cameras/lab/webrtc")
	if err != nil {
		t.Fatal("tailnet panel transport failed", err)
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusNoContent || resp.Header.Get(iceHeader) != ip {
		t.Fatalf("panel or ICE address failed, status %d", resp.StatusCode)
	}

	resp, err = client.Post("http://"+ip+":8099/api/tailscale", "application/json", bytes.NewReader([]byte("{}")))
	if err != nil {
		t.Fatal("remote permission check failed", err)
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusForbidden {
		t.Fatal("remote settings change was not denied")
	}

	var streams [4]net.Conn
	for i := range streams {
		conn, err := viewer.Dial(ctx, "udp", net.JoinHostPort(ip, "8189"))
		if err != nil {
			t.Fatal("tailnet UDP connection failed", err)
		}
		defer conn.Close()
		streams[i] = conn
		if err := conn.SetDeadline(time.Now().Add(5 * time.Second)); err != nil {
			t.Fatal(err)
		}
		if _, err := conn.Write(bytes.Repeat([]byte{byte(i + 1)}, 1200)); err != nil {
			t.Fatal(err)
		}
	}
	for i, conn := range streams {
		buf := make([]byte, 2048)
		n, err := conn.Read(buf)
		if err != nil || !bytes.Equal(buf[:n], bytes.Repeat([]byte{byte(i + 1)}, 1200)) {
			t.Fatalf("lost or crossed UDP flow %d, %v", i, err)
		}
	}
	select {
	case requests <- struct{}{}:
	case <-ctx.Done():
		t.Fatal("node did not accept drain request")
	}
	var response event
	if err := dec.Decode(&response); err != nil || response != (event{State: "busy"}) {
		t.Fatal("active viewers must postpone the restart", response, err)
	}
	if transfer != nil {
		transfer(streams)
	}
	resp, err = client.Get("http://" + ip + ":8099/api/state")
	if err != nil {
		t.Fatal("busy response interrupted viewers", err)
	}
	resp.Body.Close()
	cancel()
	select {
	case err := <-done:
		if err != nil {
			t.Fatal(err)
		}
	case <-time.After(6 * time.Second):
		t.Fatal("shutdown timeout")
	}
}

type loopbackSTUN struct{}

func (loopbackSTUN) ListenPacket(ctx context.Context, network, _ string) (net.PacketConn, error) {
	return new(net.ListenConfig).ListenPacket(ctx, network, "127.0.0.1:0")
}

// Configure only disposable localhost network services. The upstream
// all-feature test harness imports packages excluded by the release tags.
func loopbackDERP(t *testing.T) *tailcfg.DERPMap {
	stun, closeSTUN := stuntest.ServeWithPacketListener(t, loopbackSTUN{})
	t.Cleanup(closeSTUN)
	relay := derpserver.New(key.NewNode(), logger.Discard)
	t.Cleanup(func() { relay.Close() })
	endpoint := httptest.NewTLSServer(derpserver.Handler(relay))
	t.Cleanup(endpoint.Close)
	node := &tailcfg.DERPNode{Name: "local", RegionID: 1, HostName: "127.0.0.1", IPv4: "127.0.0.1", IPv6: "none", STUNTestIP: "127.0.0.1", STUNPort: stun.Port, DERPPort: endpoint.Listener.Addr().(*net.TCPAddr).Port, InsecureForTests: true}
	return &tailcfg.DERPMap{Regions: map[tailcfg.DERPRegionID]*tailcfg.DERPRegion{1: {RegionID: 1, RegionCode: "test", Nodes: []*tailcfg.DERPNode{node}}}}
}

func localControl(t *testing.T, auth bool) *testcontrol.Server {
	if testing.Short() {
		t.Skip("local integration")
	}
	for _, key := range []string{"TS_AUTH_KEY", "TS_AUTHKEY", "TS_CLIENT_ID", "TS_ID_TOKEN", "TS_CLIENT_SECRET", "TS_AUDIENCE"} {
		t.Setenv(key, "")
	}
	t.Setenv("TS_DISABLE_PORTMAPPER", "true")
	t.Setenv("TS_NO_LOGS_NO_SUPPORT", "true")
	netns.SetEnabled(false)
	t.Cleanup(func() { netns.SetEnabled(true) })
	control := &testcontrol.Server{
		RequireAuth: auth, RequireMachineAuth: auth, DERPMap: loopbackDERP(t),
		DNSConfig: &tailcfg.DNSConfig{Proxied: true}, MagicDNSDomain: "tail-scale.ts.net", Logf: logger.Discard,
	}
	control.HTTPTestServer = httptest.NewUnstartedServer(control)
	control.HTTPTestServer.Start()
	t.Cleanup(control.HTTPTestServer.Close)
	return control
}

// Exercise interactive enrollment and machine approval using only the fake
// coordinator. Its localhost login destination must never reach the real UI.
func TestInteractiveStatus(t *testing.T) {
	control := localControl(t, true)
	server := newNode(t.TempDir())
	server.ControlURL = control.HTTPTestServer.URL
	client, err := server.LocalClient()
	if err != nil {
		t.Fatal("local client startup failed")
	}
	defer server.Close()
	ctx, cancel := context.WithTimeout(t.Context(), 12*time.Second)
	defer cancel()
	logged, approved := false, false
	for ctx.Err() == nil {
		st, err := client.StatusWithoutPeers(ctx)
		if err != nil {
			t.Fatal("could not read interactive status")
		}
		if !logged && st.AuthURL != "" {
			if statusEvent(st).URL != "" || !control.CompleteAuth(st.AuthURL) {
				t.Fatal("local enrollment failed")
			}
			logged = true
		}
		if !approved && st.BackendState == "NeedsMachineAuth" && st.Self != nil {
			if !logged || statusEvent(st).State != "approval" || !control.CompleteDeviceApproval(server.ControlURL, server.ControlURL+"/admin", &st.Self.PublicKey) {
				t.Fatal("local approval failed")
			}
			approved = true
		}
		if st.BackendState == "Running" {
			if !logged || !approved || statusEvent(st).State != "online" {
				t.Fatal("missing enrollment stage")
			}
			return
		}
		time.Sleep(25 * time.Millisecond)
	}
	t.Fatal("local enrollment timed out")
}
