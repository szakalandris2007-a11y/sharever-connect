package main

import (
	"net"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"strings"
	"testing"
)

// Only members of the hosted world reach it; others on the Sharever Network are dropped,
// and a friend removed from the world is cut off without restarting the share.
func TestHostShareAdmitsOnlyWorldMembers(t *testing.T) {
	priv, _ := NewPrivateKey()
	e, err := NewEngine(EngineConfig{Port: 0}, priv, "Me")
	if err != nil {
		t.Fatal(err)
	}
	defer e.Close()
	k1, _ := NewPrivateKey()
	k2, _ := NewPrivateKey()
	anna := PeerSpec{DeviceID: "a", DisplayName: "Anna", Role: "guest", PublicKey: k1.Public().String()}
	bence := PeerSpec{DeviceID: "b", DisplayName: "Bence", Role: "host", PublicKey: k2.Public().String(), Ports: []uint16{7777}}
	// Bence is on the network only as the host of another world I visit.
	if err := e.SetSession(SessionSpec{WorldID: "mine", Role: "host", Ports: []uint16{47961}, Peers: []PeerSpec{anna}}); err != nil {
		t.Fatal(err)
	}
	if err := e.SetSession(SessionSpec{WorldID: "bence", Role: "guest", PortMap: "47962=7777", Peers: []PeerSpec{bence}}); err != nil {
		t.Fatal(err)
	}
	allows := func(k Key) bool {
		e.mu.Lock()
		f := e.fwds["mine"]
		e.mu.Unlock()
		check := senderFilter(f.allows)
		return check(&net.UDPAddr{IP: OverlayAddress(k).AsSlice(), Port: 50000})
	}
	e.mu.Lock()
	shares := e.fwds["mine"].fs
	e.mu.Unlock()
	if !allows(k1.Public()) || allows(k2.Public()) || allows(priv.Public()) {
		t.Fatal("the share must admit Anna only")
	}
	if err := e.SetSession(SessionSpec{WorldID: "mine", Role: "host", Ports: []uint16{47961}, Peers: []PeerSpec{bence}}); err != nil {
		t.Fatal(err)
	}
	if allows(k1.Public()) || !allows(k2.Public()) {
		t.Fatal("after the change only Bence may play")
	}
	e.mu.Lock()
	same := len(e.fwds["mine"].fs) == len(shares) && e.fwds["mine"].fs[0] == shares[0]
	e.mu.Unlock()
	if !same {
		t.Fatal("a member change must not restart the share")
	}
	if senderFilter(nil) != nil {
		t.Fatal("no filter means everyone")
	}
	if senderFilter(func(netip.Addr) bool { return true })(&net.TCPAddr{}) {
		t.Fatal("non-UDP senders are refused")
	}
}

// The control API answers status only with the per-user token: it lists friends and worlds.
func TestStatusNeedsToken(t *testing.T) {
	priv, _ := NewPrivateKey()
	e, err := NewEngine(EngineConfig{Port: 0}, priv, "Me")
	if err != nil {
		t.Fatal(err)
	}
	defer e.Close()
	h := controlHandler(e, strings.Repeat("t", 43))
	get := func(auth string) int {
		r := httptest.NewRequest(http.MethodGet, "http://"+apiAddress+"/v1/status", nil)
		r.Host = apiAddress
		if auth != "" {
			r.Header.Set("Authorization", auth)
		}
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		return w.Code
	}
	if c := get(""); c != http.StatusUnauthorized {
		t.Fatalf("no token: %d", c)
	}
	if c := get("Bearer wrong"); c != http.StatusUnauthorized {
		t.Fatalf("wrong token: %d", c)
	}
	if c := get("Bearer " + strings.Repeat("t", 43)); c != http.StatusOK {
		t.Fatalf("right token: %d", c)
	}
}

// Logs go into support bundles: a friend appears only as a short key fragment.
func TestPeerLabelHidesNameAndAddress(t *testing.T) {
	k, _ := NewPrivateKey()
	l := peerLabel(k.Public())
	if !strings.HasPrefix(l, "friend ") || len(l) != len("friend ")+8 {
		t.Fatalf("label %q", l)
	}
	if pathKind("203.0.113.9:51820") != "a direct link" || strings.Contains(pathKind(relayEndpoint_+"x"), relayEndpoint_) {
		t.Fatal("path kinds must not carry addresses")
	}
}
