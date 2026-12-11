package main

import (
	"net"
	"reflect"
	"strings"
	"testing"
	"time"
)

func TestQualityRatings(t *testing.T) {
	ms := time.Millisecond
	cases := []struct {
		rtts   []time.Duration
		path   string
		rating string
		warn   []string
	}{
		{[]time.Duration{30 * ms, 31 * ms, 29 * ms, 30 * ms}, "direct", "good", nil},
		{[]time.Duration{30 * ms, 31 * ms, 29 * ms, 30 * ms}, "relay", "good", []string{"relay"}},
		{[]time.Duration{180 * ms, 190 * ms, 185 * ms}, "direct", "ok", []string{"high_ping"}},
		{[]time.Duration{30 * ms, 0, 0, 30 * ms, 30 * ms}, "direct", "poor", []string{"packet_loss"}},
		{[]time.Duration{0, 0, 0}, "direct", "poor", nil},
	}
	for i, c := range cases {
		m := &member{rtts: c.rtts}
		q := m.quality(c.path)
		if q.Rating != c.rating || len(q.Warnings) != len(c.warn) {
			t.Errorf("case %d: got %s %v, want %s %v", i, q.Rating, q.Warnings, c.rating, c.warn)
			continue
		}
		for j := range c.warn {
			if q.Warnings[j] != c.warn[j] {
				t.Errorf("case %d: warnings %v, want %v", i, q.Warnings, c.warn)
			}
		}
	}
}

func TestValidateSession(t *testing.T) {
	key := "SMIj3yrft/tNqV5PgfPAbpPmbddDUVaozk6a6hmBU0w="
	bad := []SessionSpec{
		{WorldID: "w", Role: "boss"},
		{Role: "host", Ports: []uint16{7777}},
		{WorldID: "w", Role: "host"},
		{WorldID: "w", Role: "guest", Peers: []PeerSpec{{Role: "host", PublicKey: key}, {Role: "host", PublicKey: key}}},
		{WorldID: "w", Role: "guest", PortMap: "x=1"},
	}
	for i, s := range bad {
		if validateSession(&s) == nil {
			t.Errorf("case %d accepted", i)
		}
	}
	ok := SessionSpec{WorldID: "w", Role: "guest", PortMap: "17777=7777", Peers: []PeerSpec{{Role: "host", PublicKey: key}}}
	if err := validateSession(&ok); err != nil {
		t.Error(err)
	}
}

func TestForwarderCloseStopsEverything(t *testing.T) {
	l, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatal(err)
	}
	up, _ := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	defer up.Close()
	stats := &MirrorStats{}
	f := forwardUDP(udpConnAdapter{l}, func() (packetConn, error) {
		c, err := net.DialUDP("udp4", nil, up.LocalAddr().(*net.UDPAddr))
		return udpConnAdapter{c}, err
	}, nil, stats, nil)
	c, _ := net.DialUDP("udp4", nil, l.LocalAddr().(*net.UDPAddr))
	defer c.Close()
	c.Write([]byte("hello"))
	buf := make([]byte, 16)
	up.SetReadDeadline(time.Now().Add(time.Second))
	if n, _, err := up.ReadFrom(buf); err != nil || string(buf[:n]) != "hello" {
		t.Fatalf("not forwarded: %v", err)
	}
	f.Close()
	deadline := time.Now().Add(time.Second)
	for {
		stats.mu.Lock()
		s := stats.Sessions
		stats.mu.Unlock()
		if s == 0 {
			break
		}
		if time.Now().After(deadline) {
			t.Fatalf("%d sessions still open after Close", s)
		}
		time.Sleep(10 * time.Millisecond)
	}
	// The port must be free again.
	again, err := net.ListenUDP("udp4", l.LocalAddr().(*net.UDPAddr))
	if err != nil {
		t.Fatalf("port not released: %v", err)
	}
	again.Close()
}

func TestEngineHostsAndVisitsAtOnce(t *testing.T) {
	priv, _ := NewPrivateKey()
	e, err := NewEngine(EngineConfig{Port: 0}, priv, "Me")
	if err != nil {
		t.Fatal(err)
	}
	defer e.Close()
	k1, _ := NewPrivateKey()
	k2, _ := NewPrivateKey()
	friendA := PeerSpec{DeviceID: "a", DisplayName: "Anna", Role: "guest", PublicKey: k1.Public().String(), Endpoints: []string{"192.0.2.1:51888"}}
	friendB := PeerSpec{DeviceID: "b", DisplayName: "Bence", Role: "host", PublicKey: k2.Public().String(), Ports: []uint16{7777, 27015}}
	// I host "mine" (Anna plays there) and visit Bence's world at the same time.
	if err := e.SetSession(SessionSpec{WorldID: "mine", Role: "host", Ports: []uint16{47777}, Peers: []PeerSpec{friendA}}); err != nil {
		t.Fatal(err)
	}
	if err := e.SetSession(SessionSpec{WorldID: "bence", Role: "guest", PortMap: "47801=7777,47802=27015", Peers: []PeerSpec{friendB}}); err != nil {
		t.Fatal(err)
	}
	st := e.Status()
	if len(st.Sessions) != 2 || len(st.Members) != 2 || st.Session.WorldID != "bence" {
		t.Fatalf("sessions %+v members %d", st.Sessions, len(st.Members))
	}
	for _, s := range st.Sessions {
		if s.GameTraffic != "on" {
			t.Fatalf("%s: %s %s", s.WorldID, s.GameTraffic, s.Error)
		}
	}
	// Bence also plays in my world: one WireGuard peer, two worlds.
	if err := e.SetSession(SessionSpec{WorldID: "mine", Role: "host", Ports: []uint16{47777}, Peers: []PeerSpec{friendA, friendB}}); err != nil {
		t.Fatal(err)
	}
	e.mu.Lock()
	if m := e.members[k2.Public()]; len(m.worlds) != 2 {
		t.Errorf("Bence should be in both worlds, got %v", m.worlds)
	}
	e.mu.Unlock()
	e.ClearSession("bence")
	st = e.Status()
	if len(st.Sessions) != 1 || st.Sessions[0].WorldID != "mine" || len(st.Members) != 2 {
		t.Fatalf("after leaving bence: %+v, %d members", st.Sessions, len(st.Members))
	}
	// The mirror ports are free again.
	l, err := net.ListenUDP("udp4", &net.UDPAddr{IP: mirrorIP, Port: 47801})
	if err != nil {
		t.Fatalf("mirror port not released: %v", err)
	}
	l.Close()
	e.ClearSession("")
	if st = e.Status(); len(st.Sessions) != 0 || len(st.Members) != 0 || st.Session != nil {
		t.Fatalf("after leaving all: %+v", st)
	}
}

func TestAutoPortMap(t *testing.T) {
	got := autoPortMap([]uint16{7777, 7778, 27015}, map[uint16]bool{7777: true, 7778: true, 27015: true})
	want := []PortMap{{17777, 7777}, {17778, 7778}, {27016, 27015}}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %v", got)
	}
	got = autoPortMap([]uint16{7777, 27015}, map[uint16]bool{})
	if !reflect.DeepEqual(got, []PortMap{{7777, 7777}, {27015, 27015}}) {
		t.Fatalf("no clash should keep ports, got %v", got)
	}
	// Two moved query ports stay distinct and inside the LAN-list range.
	got = autoPortMap([]uint16{27015, 27016}, map[uint16]bool{27015: true, 27016: true, 27017: true})
	if got[0].Local != 27018 || got[1].Local != 27019 {
		t.Fatalf("got %v", got)
	}
}

func TestGuestMirrorAvoidsLocalHostPorts(t *testing.T) {
	pa, _ := NewPrivateKey()
	pf, _ := NewPrivateKey()
	e, err := NewEngine(EngineConfig{Port: freeUDPPort(t), Reserved: []uint16{47931}}, pa, "A")
	if err != nil {
		t.Fatal(err)
	}
	defer e.Close()
	friend := PeerSpec{DeviceID: "f", Role: "host", PublicKey: pf.Public().String(), Ports: []uint16{47930, 47931, 27015}}
	if err := e.SetSession(SessionSpec{WorldID: "mine", Role: "host", Ports: []uint16{47930}}); err != nil {
		t.Fatal(err)
	}
	if err := e.SetSession(SessionSpec{WorldID: "theirs", Role: "guest", Peers: []PeerSpec{friend}}); err != nil {
		t.Fatal(err)
	}
	var got string
	for _, s := range e.Status().Sessions {
		if s.WorldID == "theirs" {
			got = s.LocalPorts + " " + s.Error
		}
	}
	if !strings.HasPrefix(got, "57930=47930,57931=47931,") {
		t.Fatalf("guest mirror ports: %q", got)
	}
}
