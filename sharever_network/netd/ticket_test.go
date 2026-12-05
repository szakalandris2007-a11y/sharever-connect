package main

import (
	"net"
	"net/netip"
	"strings"
	"testing"
	"time"
)

func TestTicketVerify(t *testing.T) {
	key := []byte(strings.Repeat("k", 32))
	p1, _ := NewPrivateKey()
	p2, _ := NewPrivateKey()
	now := time.Now()
	tk := mintTicket(key, p1.Public(), "world-a", now.Add(time.Hour))
	if w, _, err := verifyTicket(key, tk, p1.Public(), now); err != nil || w != "world-a" {
		t.Fatalf("valid ticket refused: %v", err)
	}
	if _, _, err := verifyTicket(key, tk, p2.Public(), now); err == nil {
		t.Error("ticket accepted for another key")
	}
	if _, _, err := verifyTicket([]byte(strings.Repeat("x", 32)), tk, p1.Public(), now); err == nil {
		t.Error("ticket accepted with another relay key")
	}
	if _, _, err := verifyTicket(key, tk, p1.Public(), now.Add(2*time.Hour)); err == nil {
		t.Error("expired ticket accepted")
	}
	forged := tk[:len(tk)-3] + "AAA"
	if _, _, err := verifyTicket(key, forged, p1.Public(), now); err == nil {
		t.Error("forged signature accepted")
	}
}

// relayClient is a raw member speaking the relay protocol.
type relayClient struct {
	c   *net.UDPConn
	pub Key
	id  RelayID
}

func newRelayClient(t *testing.T) *relayClient {
	priv, _ := NewPrivateKey()
	c, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { c.Close() })
	return &relayClient{c: c, pub: priv.Public(), id: RelayIDOf(priv.Public())}
}

func (r *relayClient) send(to netip.AddrPort, b []byte) { _, _ = r.c.WriteToUDPAddrPort(b, to) }

func (r *relayClient) recv(timeout time.Duration) (byte, []byte) {
	buf := make([]byte, 2048)
	_ = r.c.SetReadDeadline(time.Now().Add(timeout))
	n, _, err := r.c.ReadFromUDPAddrPort(buf)
	if err != nil {
		return 0, nil
	}
	typ, _, payload, ok := parseRelayPacket(buf[:n])
	if !ok {
		return 0, nil
	}
	return typ, payload
}

func (r *relayClient) hello(to netip.AddrPort, tickets ...string) byte {
	payload := append([]byte{}, r.pub[:]...)
	if len(tickets) > 0 {
		payload = append(payload, '\n')
		payload = append(payload, strings.Join(tickets, "\n")...)
	}
	r.send(to, relayPacket(relayHello, r.id, payload))
	typ, _ := r.recv(time.Second)
	return typ
}

func TestRelayRequiresTicketsAndSharedWorld(t *testing.T) {
	key := []byte(strings.Repeat("s", 32))
	sock, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatal(err)
	}
	defer sock.Close()
	s := &relayServer{members: map[RelayID]*relayMember{}, byteRate: 1e6, burst: 1e6, authKey: key}
	go func() {
		buf := make([]byte, 65535)
		for {
			n, from, err := sock.ReadFromUDPAddrPort(buf)
			if err != nil {
				return
			}
			s.handle(sock, buf[:n], netip.AddrPortFrom(from.Addr().Unmap(), from.Port()))
		}
	}()
	relay := sock.LocalAddr().(*net.UDPAddr).AddrPort()
	a, b, c := newRelayClient(t), newRelayClient(t), newRelayClient(t)
	exp := time.Now().Add(time.Hour)

	if typ := a.hello(relay); typ != relayHelloNack {
		t.Fatalf("hello without ticket: got type %d, want refusal", typ)
	}
	if typ := a.hello(relay, mintTicket(key, b.pub, "w1", exp)); typ != relayHelloNack {
		t.Fatal("a ticket for someone else's key must be refused")
	}
	if typ := a.hello(relay, mintTicket(key, a.pub, "w1", exp)); typ != relayHelloAck {
		t.Fatalf("valid ticket: got type %d", typ)
	}
	if typ := b.hello(relay, mintTicket(key, b.pub, "w1", exp), mintTicket(key, b.pub, "w2", exp)); typ != relayHelloAck {
		t.Fatal("b refused")
	}
	if typ := c.hello(relay, mintTicket(key, c.pub, "w9", exp)); typ != relayHelloAck {
		t.Fatal("c refused")
	}
	// a -> b share w1: forwarded.
	a.send(relay, relayPacket(relayData, b.id, []byte("hi b")))
	if typ, p := b.recv(time.Second); typ != relayData || string(p) != "hi b" {
		t.Fatalf("a->b not forwarded: %d %q", typ, p)
	}
	// a -> c share nothing: dropped.
	a.send(relay, relayPacket(relayData, c.id, []byte("hi c")))
	if typ, _ := c.recv(300 * time.Millisecond); typ != 0 {
		t.Fatal("a->c forwarded although they share no world")
	}
	if s.dropped.Load() == 0 || s.rejected.Load() != 2 {
		t.Fatalf("counters: dropped %d rejected %d", s.dropped.Load(), s.rejected.Load())
	}
}
