package main

import (
	"crypto/rand"
	"net"
	"net/netip"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestTransferSpeedLoopback(t *testing.T) {
	if testing.Short() {
		t.Skip()
	}
	a, b, world := twoEngines(t)
	dir := t.TempDir()
	data := make([]byte, 64<<20)
	_, _ = rand.Read(data)
	src := filepath.Join(dir, "big")
	_ = os.WriteFile(src, data, 0o600)
	sha, size, _ := a.Offer(world, src)
	t0 := time.Now()
	_ = b.Fetch(world, "dev-a", sha, size, filepath.Join(dir, "out"))
	tr := waitTransfer(t, b, sha, "done")
	d := time.Since(t0)
	t.Logf("%s: 64 MB in %v = %.1f Mbit/s", tr.State, d, float64(size)*8/d.Seconds()/1e6)
}

func TestTransferSpeedRelay(t *testing.T) {
	if testing.Short() {
		t.Skip()
	}
	s, relay := startTestRelay(t)
	pa, _ := NewPrivateKey()
	pb, _ := NewPrivateKey()
	a, _ := NewEngine(EngineConfig{Relay: relay, ForceRelay: true, Port: freeUDPPort(t)}, pa, "A")
	b, _ := NewEngine(EngineConfig{Relay: relay, ForceRelay: true, Port: freeUDPPort(t)}, pb, "B")
	defer a.Close()
	defer b.Close()
	pA := PeerSpec{DeviceID: "dev-a", Role: "host", PublicKey: pa.Public().String(), Ports: []uint16{47902}}
	pB := PeerSpec{DeviceID: "dev-b", Role: "guest", PublicKey: pb.Public().String()}
	_ = a.SetSession(SessionSpec{WorldID: "w", Role: "host", Ports: []uint16{47902}, Peers: []PeerSpec{pB}})
	_ = b.SetSession(SessionSpec{WorldID: "w", Role: "guest", PortMap: "47912=47902", Peers: []PeerSpec{pA}})
	dir := t.TempDir()
	data := make([]byte, 16<<20)
	_, _ = rand.Read(data)
	src := filepath.Join(dir, "big")
	_ = os.WriteFile(src, data, 0o600)
	sha, size, _ := a.Offer("w", src)
	t0 := time.Now()
	_ = b.Fetch("w", "dev-a", sha, size, filepath.Join(dir, "out"))
	stop := make(chan struct{})
	go func() {
		for {
			select {
			case <-stop:
				return
			case <-time.After(3 * time.Second):
				t.Logf("relay: forwarded %d, dropped %d", s.forwarded.Load(), s.dropped.Load())
			}
		}
	}()
	tr := waitTransfer(t, b, sha, "done")
	close(stop)
	d := time.Since(t0)
	// A floor that catches a stalled or throttled relay path (well under 1 Mbit/s), not a benchmark: on a busy
	// PC the loopback relay measured 5.0 Mbit/s and an old 5 Mbit/s floor failed the release gate by chance.
	if mbit := float64(size) * 8 / d.Seconds() / 1e6; mbit < 2 {
		t.Errorf("relay transfer too slow: %.1f Mbit/s", mbit)
	}
	t.Logf("%s via relay: 16 MB in %v = %.1f Mbit/s (forwarded %d, dropped %d)", tr.State, d, float64(size)*8/d.Seconds()/1e6, s.forwarded.Load(), s.dropped.Load())
}

func startTestRelay(t *testing.T) (*relayServer, netip.AddrPort) {
	t.Helper()
	sock, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { sock.Close() })
	rate := 20.0 * 125000
	s := &relayServer{members: map[RelayID]*relayMember{}, byteRate: rate, burst: rate}
	go func() {
		buf := make([]byte, 65535)
		for {
			n, from, err := sock.ReadFromUDPAddrPort(buf)
			if err != nil {
				return
			}
			s.handle(sock, buf[:n], from)
		}
	}()
	return s, sock.LocalAddr().(*net.UDPAddr).AddrPort()
}
