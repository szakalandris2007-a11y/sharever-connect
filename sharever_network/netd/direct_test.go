package main

import (
	"fmt"
	"strings"
	"testing"
	"time"
)

func memberPath(e *Engine) string {
	for _, m := range e.Status().Members {
		if m.State == "connected" {
			return m.Path
		}
	}
	return ""
}

// A link that came up on the relay switches to a direct path once one answers.
func TestRelayLinkUpgradesToDirect(t *testing.T) {
	_, relay := startTestRelay(t)
	pa, _ := NewPrivateKey()
	pb, _ := NewPrivateKey()
	portA, portB := freeUDPPort(t), freeUDPPort(t)
	a, _ := NewEngine(EngineConfig{Relay: relay, AllowLoopback: true, Port: portA, Logf: func(f string, a ...any) { t.Logf("A: "+f, a...) }}, pa, "A")
	b, _ := NewEngine(EngineConfig{Relay: relay, AllowLoopback: true, Port: portB, Logf: func(f string, a ...any) { t.Logf("B: "+f, a...) }}, pb, "B")
	defer a.Close()
	defer b.Close()
	// No direct endpoints announced yet: the only way is the relay.
	pA := PeerSpec{DeviceID: "dev-a", Role: "host", PublicKey: pa.Public().String(), Ports: []uint16{47941}}
	pB := PeerSpec{DeviceID: "dev-b", Role: "guest", PublicKey: pb.Public().String()}
	_ = a.SetSession(SessionSpec{WorldID: "w", Role: "host", Ports: []uint16{47941}, Peers: []PeerSpec{pB}})
	_ = b.SetSession(SessionSpec{WorldID: "w", Role: "guest", PortMap: "47951=47941", Peers: []PeerSpec{pA}})
	waitPath := func(want string, within time.Duration) {
		t.Helper()
		deadline := time.Now().Add(within)
		for memberPath(b) != want || memberPath(a) != want {
			if time.Now().After(deadline) {
				t.Fatalf("paths a=%q b=%q, want %q", memberPath(a), memberPath(b), want)
			}
			time.Sleep(200 * time.Millisecond)
		}
	}
	waitPath("relay", 15*time.Second)
	// Now B learns A's direct endpoint (as if a later announce carried it) without
	// touching WireGuard: only the probe may move the link.
	b.mu.Lock()
	for _, m := range b.members {
		m.endpoints = append([]string{fmt.Sprintf("127.0.0.1:%d", portA)}, m.endpoints...)
	}
	b.mu.Unlock()
	waitPath("direct", 2*probeEvery+10*time.Second)
	// Traffic still flows after the switch.
	time.Sleep(3 * time.Second)
	for _, m := range b.Status().Members {
		if !strings.HasPrefix(m.Endpoint, "127.0.0.1:") || m.State != "connected" {
			t.Fatalf("after switch: %+v", m)
		}
	}
}
