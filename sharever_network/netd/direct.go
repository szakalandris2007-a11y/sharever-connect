package main

// Direct-path upgrade. A link that started on the Sharever Relay keeps checking whether
// a direct path has opened (NAT mappings change, the first punch was early). Small probe
// packets go straight to the member's announced direct endpoints over the tunnel socket;
// a matching answer switches WireGuard to that endpoint. The friend's WireGuard follows
// by itself (roaming). If the direct path dies later, rotation falls back to the relay.
//
// Wire: "SHP1" | type (1 ping, 2 pong) | 32-byte sender public key | 8-byte nonce.
// WireGuard packets start with a type byte 1..4 and three zero bytes, so they never
// look like a probe.

import (
	"bytes"
	"crypto/rand"
	"net/netip"
	"strings"
	"sync/atomic"
	"time"

	"golang.zx2c4.com/wireguard/conn"
)

const (
	probeMagic = "SHP1"
	probePing  = 1
	probePong  = 2
	probeLen   = 4 + 1 + 32 + 8
	probeEvery = 10 * time.Second
	probeValid = 5 * time.Second // a pong must answer a ping sent this recently
)

type probeEvent struct {
	nonce [8]byte
	from  netip.AddrPort
}

func probePacket(typ byte, self Key, nonce [8]byte) []byte {
	b := make([]byte, 0, probeLen)
	b = append(b, probeMagic...)
	b = append(b, typ)
	b = append(b, self[:]...)
	return append(b, nonce[:]...)
}

func parseProbe(b []byte) (typ byte, key Key, nonce [8]byte, ok bool) {
	if len(b) != probeLen || !bytes.HasPrefix(b, []byte(probeMagic)) {
		return 0, key, nonce, false
	}
	copy(key[:], b[5:37])
	copy(nonce[:], b[37:])
	return b[4], key, nonce, true
}

// handleProbe consumes a probe packet that arrived directly (not via the relay).
func (b *RelayBind) handleProbe(pkt []byte, ep conn.Endpoint) bool {
	typ, key, nonce, ok := parseProbe(pkt)
	if !ok {
		return false
	}
	from, err := netip.ParseAddrPort(ep.DstToString())
	if err != nil {
		return true
	}
	from = netip.AddrPortFrom(from.Addr().Unmap(), from.Port())
	allow := b.allowProbe.Load()
	if allow == nil || !(*allow)(key) {
		return true
	}
	switch typ {
	case probePing:
		b.preferDirect(key, from.String())
		_ = b.Bind.Send([][]byte{probePacket(probePong, b.selfKey, nonce)}, ep)
	case probePong:
		select {
		case b.pongs <- probeEvent{nonce: nonce, from: from}:
		default:
		}
	}
	return true
}

// sendProbe pings one direct endpoint string; returns the nonce.
func (b *RelayBind) sendProbe(addr string) ([8]byte, bool) {
	var nonce [8]byte
	ep, err := b.Bind.ParseEndpoint(addr)
	if err != nil {
		return nonce, false
	}
	_, _ = rand.Read(nonce[:])
	return nonce, b.Bind.Send([][]byte{probePacket(probePing, b.selfKey, nonce)}, ep) == nil
}

type sentProbe struct {
	m    *member
	addr string
	at   time.Time
}

// probeDirectLocked: called from the engine loop with e.mu held. Members connected via
// the relay get probes to each direct endpoint every probeEvery.
func (e *Engine) probeDirectLocked() {
	if e.cfg.ForceRelay {
		return
	}
	now := time.Now()
	for n, p := range e.probes {
		if now.Sub(p.at) > probeValid {
			delete(e.probes, n)
		}
	}
	for _, m := range e.members {
		if !m.connected || !strings.HasPrefix(m.stats.endpoint, relayEndpoint_) || now.Sub(m.probed) < probeEvery+m.probeGap {
			continue
		}
		m.probed = now
		for _, ep := range m.endpoints {
			if strings.HasPrefix(ep, relayEndpoint_) || len(e.probes) >= 64 {
				continue
			}
			if nonce, ok := e.bind.sendProbe(ep); ok {
				e.probes[nonce] = sentProbe{m: m, addr: ep, at: now}
			}
		}
	}
}

// pongLoop switches a member to the direct endpoint that answered.
func (e *Engine) pongLoop() {
	defer e.wg.Done()
	for {
		select {
		case <-e.stop:
			return
		case ev := <-e.bind.pongs:
			e.mu.Lock()
			p, ok := e.probes[ev.nonce]
			if ok {
				delete(e.probes, ev.nonce)
			}
			if ok && time.Since(p.at) < probeValid && e.members[p.m.key] == p.m &&
				strings.HasPrefix(p.m.stats.endpoint, relayEndpoint_) {
				// Use the address that answered: it is what the friend's NAT really maps.
				addr := ev.from.String()
				_ = e.dev.IpcSet("public_key=" + p.m.key.Hex() + "\nupdate_only=true\nendpoint=" + addr + "\n")
				e.bind.preferDirect(p.m.key, addr)
				p.m.stats.endpoint = addr
				p.m.tried = time.Now()
				p.m.switchedAt, p.m.switchRx = time.Now(), p.m.stats.rx
				e.cfg.Logf("Switched %q to a direct link %s", p.m.spec.DisplayName, addr)
			}
			e.mu.Unlock()
		}
	}
}

// directPref: a member reachable directly at addr. While direct packets keep coming,
// relayed packets from that member are attributed to the direct endpoint, so WireGuard
// roaming cannot flip a working direct link back to the relay.
type directPref struct {
	ep     conn.Endpoint
	addr   string
	lastRx atomic.Int64
}

const directQuiet = 15 * time.Second // no direct packet for this long: the relay may take over again

func (b *RelayBind) preferDirect(key Key, addr string) {
	ep, err := b.Bind.ParseEndpoint(addr)
	if err != nil {
		return
	}
	id := RelayIDOf(key)
	b.prefMu.Lock()
	defer b.prefMu.Unlock()
	if old := b.prefByID[id]; old != nil {
		if old.addr == addr {
			old.lastRx.Store(time.Now().UnixNano())
			return
		}
		delete(b.prefByAddr, old.addr)
	}
	p := &directPref{ep: ep, addr: addr}
	p.lastRx.Store(time.Now().UnixNano())
	b.prefByID[id], b.prefByAddr[addr] = p, p
}

func (b *RelayBind) dropDirect(key Key) {
	id := RelayIDOf(key)
	b.prefMu.Lock()
	defer b.prefMu.Unlock()
	if p := b.prefByID[id]; p != nil {
		delete(b.prefByAddr, p.addr)
		delete(b.prefByID, id)
	}
}

func (b *RelayBind) sawDirect(addr string) {
	b.prefMu.RLock()
	p := b.prefByAddr[addr]
	b.prefMu.RUnlock()
	if p != nil {
		p.lastRx.Store(time.Now().UnixNano())
	}
}

func (b *RelayBind) directFor(id RelayID) conn.Endpoint {
	b.prefMu.RLock()
	p := b.prefByID[id]
	b.prefMu.RUnlock()
	if p == nil || time.Since(time.Unix(0, p.lastRx.Load())) > directQuiet {
		return nil
	}
	return p.ep
}

// directQuietFor: how long the preferred direct path of key has been silent (0 = none set).
func (b *RelayBind) directQuietFor(key Key) (string, time.Duration) {
	b.prefMu.RLock()
	p := b.prefByID[RelayIDOf(key)]
	b.prefMu.RUnlock()
	if p == nil {
		return "", 0
	}
	return p.addr, time.Since(time.Unix(0, p.lastRx.Load()))
}

// checkDirectLocked falls back to the relay when an upgraded direct path goes quiet
// (or never carried traffic after the switch). Engine loop, e.mu held.
func (e *Engine) checkDirectLocked(m *member, s peerStats) {
	addr, quiet := e.bind.directQuietFor(m.key)
	if addr == "" || s.endpoint != addr {
		return
	}
	failedSwitch := !m.switchedAt.IsZero() && time.Since(m.switchedAt) > 8*time.Second && s.rx <= m.switchRx
	if !m.switchedAt.IsZero() && time.Since(m.switchedAt) > 8*time.Second {
		m.switchedAt = time.Time{}
	}
	if !failedSwitch && quiet < directQuiet {
		return
	}
	e.bind.dropDirect(m.key)
	for _, ep := range m.endpoints {
		if strings.HasPrefix(ep, relayEndpoint_) {
			_ = e.dev.IpcSet("public_key=" + m.key.Hex() + "\nupdate_only=true\nendpoint=" + ep + "\n")
			m.stats.endpoint = ep
		}
	}
	m.probeGap = min(max(2*m.probeGap, time.Minute), 10*time.Minute)
	m.probed = time.Now()
	e.cfg.Logf("Direct link to %q stopped working, back on the Sharever Relay", m.spec.DisplayName)
}
