package main

import (
	"encoding/binary"
	"net/netip"
	"testing"
)

func udpPacket(src, dst netip.Addr, sport, dport uint16, payload []byte) []byte {
	total := 20 + 8 + len(payload)
	p := make([]byte, total)
	p[0] = 0x45
	binary.BigEndian.PutUint16(p[2:4], uint16(total))
	p[8] = 64
	p[9] = 17
	s, d := src.As4(), dst.As4()
	copy(p[12:16], s[:])
	copy(p[16:20], d[:])
	binary.BigEndian.PutUint16(p[10:12], ^fold(sum(p[:20], 0)))
	u := p[20:]
	binary.BigEndian.PutUint16(u[0:2], sport)
	binary.BigEndian.PutUint16(u[2:4], dport)
	binary.BigEndian.PutUint16(u[4:6], uint16(8+len(payload)))
	copy(u[8:], payload)
	c := ^fold(sum(u, pseudo(p, 17, len(u))))
	if c == 0 {
		c = 0xffff
	}
	binary.BigEndian.PutUint16(u[6:8], c)
	return p
}

func checksumsValid(t *testing.T, p []byte) {
	t.Helper()
	if fold(sum(p[:20], 0)) != 0xffff {
		t.Fatal("bad IPv4 header checksum")
	}
	u := p[20:]
	if fold(sum(u, pseudo(p, 17, len(u)))) != 0xffff {
		t.Fatal("bad UDP checksum")
	}
}

// A2S_INFO request as sent by Steam's LAN browser.
var a2sInfo = append([]byte{0xff, 0xff, 0xff, 0xff, 'T'}, append([]byte("Source Engine Query"), 0)...)

func TestFanoutTurnsBroadcastIntoUnicastPerPeer(t *testing.T) {
	self := netip.MustParseAddr("10.77.1.10")
	f := &FanoutTUN{self: self, broadcast: directedBroadcast(Overlay)}
	peers := []netip.Addr{netip.MustParseAddr("10.77.2.20"), netip.MustParseAddr("10.77.3.30")}
	f.SetPeers(peers)
	for _, dst := range []string{"255.255.255.255", "10.77.255.255"} {
		in := udpPacket(self, netip.MustParseAddr(dst), 54321, 27015, a2sInfo)
		out := f.expand(in)
		if len(out) != 2 {
			t.Fatalf("%s: want 2 copies, got %d", dst, len(out))
		}
		for i, p := range out {
			if got := netip.AddrFrom4([4]byte(p[16:20])); got != peers[i] {
				t.Fatalf("copy %d goes to %s", i, got)
			}
			if netip.AddrFrom4([4]byte(p[12:16])) != self || binary.BigEndian.Uint16(p[20:22]) != 54321 {
				t.Fatal("source address or port changed; the server reply would miss the game")
			}
			checksumsValid(t, p)
		}
	}
	if f.Stats.DiscoveryHit.Load() != 2 || f.Stats.CopiesSent.Load() != 4 {
		t.Fatalf("stats: %d hits, %d copies", f.Stats.DiscoveryHit.Load(), f.Stats.CopiesSent.Load())
	}
}

func TestFanoutLeavesUnicastAndForeignBroadcastAlone(t *testing.T) {
	self := netip.MustParseAddr("10.77.1.10")
	f := &FanoutTUN{self: self, broadcast: directedBroadcast(Overlay)}
	f.SetPeers([]netip.Addr{netip.MustParseAddr("10.77.2.20")})
	uni := udpPacket(self, netip.MustParseAddr("10.77.2.20"), 1, 7777, []byte("x"))
	if out := f.expand(uni); len(out) != 1 || string(out[0]) != string(uni) {
		t.Fatal("unicast packet was modified")
	}
	foreign := udpPacket(netip.MustParseAddr("192.168.1.5"), netip.MustParseAddr("255.255.255.255"), 1, 27015, a2sInfo)
	if out := f.expand(foreign); len(out) != 1 || string(out[0]) != string(foreign) {
		t.Fatal("fanned out a broadcast this machine did not originate on the overlay")
	}
}

func TestFanoutWithoutPeersDrops(t *testing.T) {
	self := netip.MustParseAddr("10.77.1.10")
	f := &FanoutTUN{self: self, broadcast: directedBroadcast(Overlay)}
	f.SetPeers(nil)
	if out := f.expand(udpPacket(self, netip.MustParseAddr("255.255.255.255"), 1, 27015, a2sInfo)); len(out) != 0 {
		t.Fatal("expected drop")
	}
	if f.Stats.NoPeers.Load() != 1 {
		t.Fatal("drop not counted")
	}
}

func TestDirectedBroadcast(t *testing.T) {
	if got := directedBroadcast(netip.MustParsePrefix("10.77.0.0/16")); got.String() != "10.77.255.255" {
		t.Fatal(got)
	}
}

func TestOverlayAddressStableAndInRange(t *testing.T) {
	for i := 0; i < 500; i++ {
		k, _ := NewPrivateKey()
		a := OverlayAddress(k.Public())
		if !Overlay.Contains(a) || a.As4()[3] == 0 || a.As4()[3] == 255 || a == directedBroadcast(Overlay) {
			t.Fatalf("bad address %s", a)
		}
		if a != OverlayAddress(k.Public()) {
			t.Fatal("address not stable")
		}
	}
}

func TestInviteRoundTrip(t *testing.T) {
	k, _ := NewPrivateKey()
	inv := Invite{Version: 1, Name: "Laptop", PublicKey: k.Public().String(), Endpoints: []string{"192.168.1.175:51888", "84.1.2.3:51888"}}
	got, key, err := DecodeInvite("  " + inv.Encode() + "\r\n")
	if err != nil || key != k.Public() || got.Name != "Laptop" || len(got.Endpoints) != 2 {
		t.Fatal(got, err)
	}
	if _, _, err := DecodeInvite("SHN1.garbage!!"); err == nil {
		t.Fatal("accepted garbage")
	}
}

func TestStunParsesXorMappedAddress(t *testing.T) {
	_, tx := stunRequest()
	resp := make([]byte, 20+12)
	binary.BigEndian.PutUint16(resp[0:2], 0x0101)
	binary.BigEndian.PutUint16(resp[2:4], 12)
	binary.BigEndian.PutUint32(resp[4:8], stunCookie)
	copy(resp[8:20], tx[:])
	a := resp[20:]
	binary.BigEndian.PutUint16(a[0:2], 0x0020)
	binary.BigEndian.PutUint16(a[2:4], 8)
	a[5] = 1
	binary.BigEndian.PutUint16(a[6:8], 51888^(stunCookie>>16))
	binary.BigEndian.PutUint32(a[8:12], binary.BigEndian.Uint32([]byte{84, 1, 2, 3})^stunCookie)
	got, err := parseStunResponse(resp, tx)
	if err != nil || got.String() != "84.1.2.3:51888" {
		t.Fatal(got, err)
	}
}

func TestA2SPortRewrite(t *testing.T) {
	b := []byte("\xff\xff\xff\xffI\x11")
	for _, s := range []string{"The Island", "TheIsland", "ark_survival_evolved", "ARK"} {
		b = append(append(b, s...), 0)
	}
	b = append(b, 0, 0, 0, 10, 0, 'd', 'w', 0, 1)
	b = append(append(b, "1.0"...), 0)
	b = append(b, 0x80|0x10, 0, 0) // EDF: port + steam id flag
	binary.LittleEndian.PutUint16(b[len(b)-2:], 7777)
	rewriteA2SPort(b, map[uint16]uint16{7777: 17777})
	if got := binary.LittleEndian.Uint16(b[len(b)-2:]); got != 17777 {
		t.Fatal(got)
	}
	m, err := parsePortMaps("17777=7777, 27015")
	if err != nil || m[0] != (PortMap{17777, 7777}) || m[1] != (PortMap{27015, 27015}) {
		t.Fatal(m, err)
	}
}

func TestTagA2SName(t *testing.T) {
	b := append([]byte("\xff\xff\xff\xffI\x11The Island - (v361.7)\x00TheIsland\x00"), 0)
	got := string(tagA2SName(b, " [Sharever]"))
	if got[6:] != "The Island [Sharever] - (v361.7)\x00TheIsland\x00\x00" {
		t.Fatalf("%q", got)
	}
}
