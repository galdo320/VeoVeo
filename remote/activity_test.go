package main

import (
	"bufio"
	"context"
	"encoding/json"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"
	"time"

	"tailscale.com/tsnet"
)

// The browser integration fixture does not send control commands.
func run(ctx context.Context, nas *tsnet.Server, out *json.Encoder) error {
	return supervise(ctx, nas, out, nil)
}

func expireActivity(a *activity) {
	a.mu.Lock()
	a.last = time.Now().Add(-quietPeriod)
	a.mu.Unlock()
}

func TestAtomicDrain(t *testing.T) {
	for range 500 {
		a := &activity{}
		var admitted, draining bool
		var jobs sync.WaitGroup
		jobs.Go(func() { admitted = a.beginPacket() })
		jobs.Go(func() { draining = a.drain() })
		jobs.Wait()
		if admitted == draining {
			t.Fatal("exactly one of drain and new traffic must succeed")
		}
		if admitted {
			if a.drain() {
				t.Fatal("drained in the middle of a packet")
			}
			a.endPacket()
			if a.drain() {
				t.Fatal("drained before the quiet period")
			}
			expireActivity(a)
			if !a.drain() {
				t.Fatal("idle node did not drain")
			}
		}
		if a.beginPacket() || a.drain() {
			t.Fatal("accepted traffic or repeated drain after success")
		}
	}
}

func TestHTTPDrain(t *testing.T) {
	client, server := net.Pipe()
	defer client.Close()
	defer server.Close()
	a := &activity{}
	for _, state := range []http.ConnState{http.StateNew, http.StateActive} {
		a.connState(server, state)
		expireActivity(a)
		if a.drain() {
			t.Fatal("accepted TCP stream still open", state)
		}
	}
	a.connState(server, http.StateIdle)
	if a.drain() {
		t.Fatal("client just completed its last request")
	}
	expireActivity(a)
	if !a.drain() {
		t.Fatal("idle connection blocked restart")
	}
	a.connState(server, http.StateActive)
	client.SetReadDeadline(time.Now().Add(time.Second))
	if _, err := client.Read(make([]byte, 1)); err != io.EOF {
		t.Fatal("accepted request after successful drain", err)
	}
}

func TestStreamingHTTP(t *testing.T) {
	a := &activity{}
	stream := make(chan struct{})
	closed := make(chan struct{}, 1)
	srv := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Write([]byte("start"))
		w.(http.Flusher).Flush()
		select {
		case <-stream:
			w.Write([]byte("end"))
		case <-r.Context().Done():
		}
	}))
	srv.Config.ConnState = func(c net.Conn, state http.ConnState) {
		a.connState(c, state)
		if state == http.StateClosed {
			closed <- struct{}{}
		}
	}
	srv.Start()
	defer srv.Close()
	req, _ := http.NewRequest("GET", srv.URL, nil)
	req.Close = true
	resp, err := srv.Client().Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	expireActivity(a)
	if a.drain() {
		t.Fatal("drain interrupted a streaming HTTP transfer")
	}
	close(stream)
	data, err := io.ReadAll(resp.Body)
	if err != nil || string(data) != "startend" {
		t.Fatal("incomplete response", err)
	}
	select {
	case <-closed:
	case <-time.After(time.Second):
		t.Fatal("HTTP connection did not close")
	}
	if a.drain() {
		t.Fatal("ignored recent completed download")
	}
	expireActivity(a)
	if !a.drain() {
		t.Fatal("idle node did not drain")
	}
}

func TestInputEOF(t *testing.T) {
	ctx, cancel := context.WithTimeout(t.Context(), 3*time.Second)
	defer cancel()
	reader, writer := io.Pipe()
	defer reader.Close()
	requests := make(chan struct{})
	go readCommands(ctx, reader, requests, cancel)
	io.WriteString(writer, "unknown\ndrain\n")
	select {
	case <-requests:
	case <-ctx.Done():
		t.Fatal("missing drain request")
	}
	writer.Close()
	<-ctx.Done()
	if ctx.Err() != context.Canceled {
		t.Fatal("EOF did not stop node")
	}
}

func TestQuietNodeDrain(t *testing.T) {
	control := localControl(t, false)
	nas := newNode(t.TempDir())
	nas.ControlURL = control.HTTPTestServer.URL
	ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
	defer cancel()
	stdin, command := io.Pipe()
	defer command.Close()
	defer stdin.Close()
	output, stdout := io.Pipe()
	defer output.Close()
	requests := make(chan struct{})
	go readCommands(ctx, stdin, requests, cancel)
	done := make(chan error, 1)
	go func() {
		done <- supervise(ctx, nas, json.NewEncoder(stdout), requests)
		stdout.Close()
	}()
	scanner := bufio.NewScanner(output)
	online, drained := false, false
	for scanner.Scan() {
		var msg event
		if json.Unmarshal(scanner.Bytes(), &msg) != nil {
			t.Fatal("invalid protocol")
		}
		if msg.State == "online" && !online {
			online = true
			io.WriteString(command, "drain\n")
		} else if online {
			drained = scanner.Text() == `{"state":"drained"}`
		}
	}
	if !drained || <-done != nil {
		t.Fatal("idle node did not acknowledge and exit cleanly")
	}
}
