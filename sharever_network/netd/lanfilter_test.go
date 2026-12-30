package main

import (
	"net/netip"
	"testing"

	"golang.zx2c4.com/wireguard/tun"
)

func lanPacket(proto byte, port uint16, frag uint16) []byte {
	p := make([]byte, 40)
	p[0], p[3], p[9] = 0x45, 40, proto
	p[6], p[7] = byte(frag>>8), byte(frag)
	p[22], p[23] = byte(port>>8), byte(port)
	return p
}

func TestLanAllows(t *testing.T) {
	echo := lanPacket(1, 0, 0)
	echo[20] = 8
	redirect := lanPacket(1, 0, 0)
	redirect[20] = 5
	for name, c := range map[string]struct {
		pkt  []byte
		want bool
	}{
		"terraria":           {lanPacket(6, 7777, 0), true},
		"factorio":           {lanPacket(17, 34197, 0), true},
		"smb":                {lanPacket(6, 445, 0), false},
		"remote desktop":     {lanPacket(6, 3389, 0), false},
		"remote desktop u":   {lanPacket(17, 3389, 0), false},
		"netbios":            {lanPacket(17, 137, 0), false},
		"connect api":        {lanPacket(6, 47771, 0), false},
		"first fragment":     {lanPacket(17, 445, 0x2000), false},
		"later fragment":     {lanPacket(17, 445, 185), true},
		"rewriting fragment": {lanPacket(17, 445, 1), false},
		"tcp fragment":       {lanPacket(6, 7777, 185), false},
		"ping":               {echo, true},
		"redirect":           {redirect, false},
		"gre":                {lanPacket(47, 0, 0), false},
		"ipv6":               {append([]byte{0x60}, make([]byte, 50)...), false},
		"short":              {[]byte{0x45}, false},
	} {
		if got := lanAllows(c.pkt); got != c.want {
			t.Errorf("%s: %v, want %v", name, got, c.want)
		}
	}
}

type sinkTUN struct {
	tun.Device
	got int
}

func (s *sinkTUN) Write(b [][]byte, _ int) (int, error) { s.got += len(b); return len(b), nil }

func TestFanoutRefusesOnWrite(t *testing.T) {
	sink := &sinkTUN{}
	f := &FanoutTUN{Device: sink}
	at := func(p []byte) []byte { return append(make([]byte, 16), p...) }
	n, err := f.Write([][]byte{at(lanPacket(6, 445, 0)), at(lanPacket(6, 7777, 0))}, 16)
	if n != 2 || err != nil || sink.got != 1 || f.Stats.Refused.Load() != 1 {
		t.Fatalf("n=%d err=%v passed=%d refused=%d", n, err, sink.got, f.Stats.Refused.Load())
	}
}

func TestMinecraftAnnounceIsFannedOut(t *testing.T) {
	self, peer := netip.MustParseAddr("10.77.1.2"), netip.MustParseAddr("10.77.3.4")
	f := &FanoutTUN{self: self}
	f.SetPeers([]netip.Addr{peer})
	p := lanPacket(17, 4445, 0)
	copy(p[12:16], self.AsSlice())
	copy(p[16:20], minecraftLAN.AsSlice())
	out := f.expand(p)
	if len(out) != 1 || netip.AddrFrom4([4]byte(out[0][16:20])) != peer {
		t.Fatalf("got %v", out)
	}
}
