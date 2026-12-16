package main

import (
	"net"
	"net/http"
	"sync"
	"time"
)

// A restart must not cut off a live viewer, a clip transfer, or a browser
// reconnecting between requests. Admission and the final idle check share one
// lock. No socket I/O is performed while holding it.
const quietPeriod = 2 * time.Minute

type activity struct {
	mu       sync.Mutex
	tcp      map[net.Conn]bool
	udp      int
	last     time.Time
	draining bool
}

// HTTP/1.1 StateNew includes clients still sending headers. StateActive lasts
// until the complete response is written, even for long-running downloads.
func (a *activity) connState(c net.Conn, state http.ConnState) {
	a.mu.Lock()
	if state == http.StateNew || state == http.StateActive {
		if a.draining {
			a.mu.Unlock()
			c.Close()
			return
		}
		if a.tcp == nil {
			a.tcp = make(map[net.Conn]bool)
		}
		a.tcp[c] = true
	} else if a.tcp[c] {
		delete(a.tcp, c)
		a.last = time.Now()
	}
	a.mu.Unlock()
}

// Count packets in both directions. A viewer may send very little traffic
// while still receiving video and audio from the recorder.
func (a *activity) beginPacket() bool {
	a.mu.Lock()
	defer a.mu.Unlock()
	if a.draining {
		return false
	}
	a.udp++
	return true
}

func (a *activity) endPacket() {
	a.mu.Lock()
	a.udp--
	a.last = time.Now()
	a.mu.Unlock()
}

func (a *activity) drain() bool {
	a.mu.Lock()
	defer a.mu.Unlock()
	if a.draining || len(a.tcp) != 0 || a.udp != 0 || time.Since(a.last) < quietPeriod {
		return false
	}
	a.draining = true
	return true
}
