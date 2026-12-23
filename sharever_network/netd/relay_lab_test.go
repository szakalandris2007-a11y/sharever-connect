package main

import (
	"crypto/rand"
	"fmt"
	mrand "math/rand"
	"net"
	"net/netip"
	"os"
	"path/filepath"
	"sort"
	"sync"
	"testing"
	"time"

	"gvisor.dev/gvisor/pkg/tcpip"
	"gvisor.dev/gvisor/pkg/tcpip/transport/tcp"
)

// TestRelayLossRecoveryLab sends a save through the relay over simulated internet paths (round trip, random
// loss, reordering) with the tunnel's TCP on classic SACK recovery (what netd uses, see tuneTunnelTCP) and
// with gVisor's RACK, and prints throughput, the share of resent segments and whether it finished.
// It takes minutes, so it runs only on request: SHAREVER_NET_LAB=1 go test -run RelayLossRecoveryLab -v .
func TestRelayLossRecoveryLab(t *testing.T) {
	if os.Getenv("SHAREVER_NET_LAB") == "" {
		t.Skip("set SHAREVER_NET_LAB=1 to run the relay loss-recovery lab")
	}
	type path struct {
		rtt     time.Duration
		loss    float64 // each direction
		reorder float64 // share of packets held back a few ms
	}
	paths := []path{
		{30 * time.Millisecond, 0, 0}, {30 * time.Millisecond, 0.005, 0}, {30 * time.Millisecond, 0.02, 0},
		{120 * time.Millisecond, 0, 0}, {120 * time.Millisecond, 0.005, 0}, {120 * time.Millisecond, 0.02, 0},
		{30 * time.Millisecond, 0.005, 0.01}, {120 * time.Millisecond, 0.005, 0.01},
	}
	size := 8 << 20
	if v := os.Getenv("SHAREVER_NET_LAB_MB"); v != "" {
		var mb int
		fmt.Sscan(v, &mb)
		size = mb << 20
	}
	t.Logf("%-6s %-6s %-8s | %-28s | %-28s", "RTT", "loss", "reorder", "classic SACK (netd)", "RACK (gVisor default)")
	for _, p := range paths {
		var cells []string
		for _, rack := range []bool{false, true} {
			r := labRun(t, size, p.rtt, p.loss, p.reorder, rack)
			cells = append(cells, r)
		}
		t.Logf("%-6v %-6.1f%% %-7.0f%% | %-28s | %-28s", p.rtt, p.loss*100, p.reorder*100, cells[0], cells[1])
	}
}

func labRun(t *testing.T, size int, rtt time.Duration, loss, reorder float64, rack bool) string {
	s, relay := startTestRelay(t)
	_ = s
	// Each engine reaches the relay through its own impaired path; together they add up to rtt.
	pa, pb := startImpairedPath(t, relay, rtt/4, loss, reorder), startImpairedPath(t, relay, rtt/4, loss, reorder)
	ka, _ := NewPrivateKey()
	kb, _ := NewPrivateKey()
	a, err := NewEngine(EngineConfig{Relay: pa, ForceRelay: true, Port: freeUDPPort(t)}, ka, "A")
	if err != nil {
		t.Fatal(err)
	}
	defer a.Close()
	b, err := NewEngine(EngineConfig{Relay: pb, ForceRelay: true, Port: freeUDPPort(t)}, kb, "B")
	if err != nil {
		t.Fatal(err)
	}
	defer b.Close()
	if rack {
		for _, e := range []*Engine{a, b} {
			st, err := tunnelStack(e.tnet)
			if err != nil {
				t.Fatal(err)
			}
			o := tcpip.TCPRecovery(tcpip.TCPRACKLossDetection)
			_ = st.SetTransportProtocolOption(tcp.ProtocolNumber, &o)
		}
	}
	pA := PeerSpec{DeviceID: "dev-a", Role: "host", PublicKey: ka.Public().String(), Ports: []uint16{47902}}
	pB := PeerSpec{DeviceID: "dev-b", Role: "guest", PublicKey: kb.Public().String()}
	_ = a.SetSession(SessionSpec{WorldID: "w", Role: "host", Ports: []uint16{47902}, Peers: []PeerSpec{pB}})
	_ = b.SetSession(SessionSpec{WorldID: "w", Role: "guest", PortMap: "47912=47902", Peers: []PeerSpec{pA}})
	dir := t.TempDir()
	data := make([]byte, size)
	_, _ = rand.Read(data)
	src := filepath.Join(dir, "big")
	_ = os.WriteFile(src, data, 0o600)
	sha, n, _ := a.Offer("w", src)
	t0 := time.Now()
	_ = b.Fetch("w", "dev-a", sha, n, filepath.Join(dir, "out"))
	limit := 120 * time.Second
	var got TransferStatus
	for time.Since(t0) < limit {
		for _, tr := range b.Status().Transfers {
			if tr.SHA256 == sha && tr.Direction == "receive" {
				got = tr
			}
		}
		if got.State == "done" || got.State == "failed" {
			break
		}
		time.Sleep(50 * time.Millisecond)
	}
	d := time.Since(t0)
	st, _ := tunnelStack(a.tnet)
	sent, resent := st.Stats().TCP.SegmentsSent.Value(), st.Stats().TCP.Retransmits.Value()
	share := 0.0
	if sent > 0 {
		share = float64(resent) / float64(sent) * 100
	}
	if got.State != "done" {
		return fmt.Sprintf("NOT DONE %d%% %.0fs rs %.0f%%", got.Bytes*100/int64(size), d.Seconds(), share)
	}
	return fmt.Sprintf("%5.1f Mbit/s %4.0fs rs %4.1f%%", float64(size)*8/d.Seconds()/1e6, d.Seconds(), share)
}

// startImpairedPath is a UDP hop between one engine and the relay: each packet waits oneWay, a loss share
// never arrives, and a reorder share waits 2-6 ms longer than the rest. Both directions are impaired.
func startImpairedPath(t *testing.T, relay netip.AddrPort, oneWay time.Duration, loss, reorder float64) netip.AddrPort {
	t.Helper()
	sock, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatal(err)
	}
	_ = sock.SetReadBuffer(8 << 20)
	_ = sock.SetWriteBuffer(8 << 20)
	t.Cleanup(func() { sock.Close() })
	q := &delayQueue{sock: sock, wake: make(chan struct{}, 1)}
	go q.run()
	var engine netip.AddrPort
	rng := mrand.New(mrand.NewSource(1))
	go func() {
		buf := make([]byte, 65535)
		for {
			n, from, err := sock.ReadFromUDPAddrPort(buf)
			if err != nil {
				return
			}
			to := relay
			if from == relay {
				to = engine
			} else {
				engine = from
			}
			if !to.IsValid() || rng.Float64() < loss {
				continue
			}
			at := time.Now().Add(oneWay)
			if rng.Float64() < reorder {
				at = at.Add(time.Duration(2+rng.Intn(5)) * time.Millisecond)
			}
			q.push(append([]byte(nil), buf[:n]...), to, at)
		}
	}()
	return sock.LocalAddr().(*net.UDPAddr).AddrPort()
}

type delayed struct {
	b  []byte
	to netip.AddrPort
	at time.Time
	n  uint64
}

type delayQueue struct {
	mu   sync.Mutex
	sock *net.UDPConn
	q    []delayed
	n    uint64
	wake chan struct{}
}

func (d *delayQueue) push(b []byte, to netip.AddrPort, at time.Time) {
	d.mu.Lock()
	d.n++
	d.q = append(d.q, delayed{b, to, at, d.n})
	sort.Slice(d.q, func(i, j int) bool {
		if d.q[i].at.Equal(d.q[j].at) {
			return d.q[i].n < d.q[j].n
		}
		return d.q[i].at.Before(d.q[j].at)
	})
	d.mu.Unlock()
	select {
	case d.wake <- struct{}{}:
	default:
	}
}

func (d *delayQueue) run() {
	for {
		d.mu.Lock()
		var wait time.Duration = time.Second
		for len(d.q) > 0 && !time.Now().Before(d.q[0].at) {
			p := d.q[0]
			d.q = d.q[1:]
			d.mu.Unlock()
			if _, err := d.sock.WriteToUDPAddrPort(p.b, p.to); err != nil && isClosed(err) {
				return
			}
			d.mu.Lock()
		}
		if len(d.q) > 0 {
			wait = time.Until(d.q[0].at)
		}
		d.mu.Unlock()
		select {
		case <-d.wake:
		case <-time.After(wait):
		}
	}
}

func isClosed(err error) bool {
	return err != nil && (err == net.ErrClosed || os.IsNotExist(err) || isNetClosed(err))
}

func isNetClosed(err error) bool {
	ne, ok := err.(*net.OpError)
	return ok && ne.Err != nil && ne.Err.Error() == "use of closed network connection"
}
