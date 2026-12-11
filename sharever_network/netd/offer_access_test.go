package main

import (
	"context"
	"net/netip"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// twoEnginesMayHost is twoEngines with the guest's host eligibility as sharever.app lists it to the host.
func twoEnginesMayHost(t *testing.T, mayHost *bool) (*Engine, *Engine, string) {
	t.Helper()
	a, b, world := twoEngines(t)
	a.mu.Lock()
	spec := *a.sessions[world]
	a.mu.Unlock()
	peers := append([]PeerSpec{}, spec.Peers...)
	for i := range peers {
		peers[i].MayHost = mayHost
	}
	spec.Peers = peers
	if err := a.SetSession(spec); err != nil {
		t.Fatal(err)
	}
	return a, b, world
}

func fetchOutcome(t *testing.T, a, b *Engine, world string) string {
	t.Helper()
	src := filepath.Join(t.TempDir(), "save.zip")
	_ = os.WriteFile(src, []byte("a crew save"), 0o600)
	sha, size, err := a.Offer(world, src)
	if err != nil {
		t.Fatal(err)
	}
	if err := b.Fetch(world, "dev-a", sha, size, filepath.Join(t.TempDir(), "in.zip")); err != nil {
		t.Fatal(err)
	}
	return waitTransfer(t, b, sha, "done").State
}

// B1: a save copy goes only to PCs that may host the world, never to a friend who only plays on it.
func TestOfferedSaveOnlyForPCsThatMayHost(t *testing.T) {
	no, yes := false, true
	a, b, world := twoEnginesMayHost(t, &no)
	if got := fetchOutcome(t, a, b, world); got != "failed" {
		t.Fatalf("a play-only friend got the save: %s", got)
	}
	a, b, world = twoEnginesMayHost(t, &yes)
	if got := fetchOutcome(t, a, b, world); got != "done" {
		t.Fatalf("a crew PC that may host didn't get the save: %s", got)
	}
}

// Older sharever.app versions don't say who may host: crew copies keep working as before.
func TestOfferWithoutHostInfoKeepsWorking(t *testing.T) {
	a, b, world := twoEnginesMayHost(t, nil)
	if got := fetchOutcome(t, a, b, world); got != "done" {
		t.Fatalf("without mayHost the copy stopped working: %s", got)
	}
}

// L13: netd moves any package Connect may report (world_handoff.MAX_BYTES, 64 GB).
func TestTransferLimitMatchesConnect(t *testing.T) {
	if maxTransferSize != 64<<30 {
		t.Fatalf("maxTransferSize is %d, Connect reports up to 64 GB", int64(maxTransferSize))
	}
}

// F3: once sharever.app always says who may host (2.12), a peer it says nothing about gets no save.
func TestStrictSiteRefusesPeersWithoutHostInfo(t *testing.T) {
	a, b, world := twoEnginesMayHost(t, nil)
	a.mu.Lock()
	spec := *a.sessions[world]
	a.mu.Unlock()
	spec.StrictHosts = true
	if err := a.SetSession(spec); err != nil {
		t.Fatal(err)
	}
	if got := fetchOutcome(t, a, b, world); got != "failed" {
		t.Fatalf("a peer without mayHost got the save from a 2.12 site's session: %s", got)
	}
}

// collidingKeys returns two public keys whose network addresses are the same.
func collidingKeys(t *testing.T) (Key, Key) {
	t.Helper()
	seen := map[netip.Addr]Key{}
	for i := 0; i < 20000; i++ {
		priv, err := NewPrivateKey()
		if err != nil {
			t.Fatal(err)
		}
		pub := priv.Public()
		addr := OverlayAddress(pub)
		if other, ok := seen[addr]; ok {
			return other, pub
		}
		seen[addr] = pub
	}
	t.Fatal("no colliding keys found")
	return Key{}, Key{}
}

// F5: a play-only friend whose key collides with a crew PC's address is left out of the network.
func TestCollidingPlayOnlyPeerIsLeftOut(t *testing.T) {
	a, _, world := twoEngines(t)
	crewKey, friendKey := collidingKeys(t)
	yes, no := true, false
	a.mu.Lock()
	spec := *a.sessions[world]
	a.mu.Unlock()
	spec.Peers = append(append([]PeerSpec{}, spec.Peers...),
		PeerSpec{DeviceID: "crew", DisplayName: "Crew", Role: "guest", PublicKey: crewKey.String(), MayHost: &yes},
		PeerSpec{DeviceID: "friend", DisplayName: "Friend", Role: "guest", PublicKey: friendKey.String(), MayHost: &no})
	if err := a.SetSession(spec); err != nil {
		t.Fatal(err)
	}
	a.mu.Lock()
	defer a.mu.Unlock()
	if _, ok := a.members[friendKey]; ok {
		t.Fatal("the play-only friend with a colliding address is still a member")
	}
	if _, ok := a.members[crewKey]; !ok {
		t.Fatal("the crew PC that may host lost its place because of the friend")
	}
}

// F5: a save is served only when every member at the caller's address may host the world.
func TestSaveNeedsEveryMemberAtTheAddressToMayHost(t *testing.T) {
	yes, no := true, false
	a, b, world := twoEnginesMayHost(t, &yes)
	impostor, _ := NewPrivateKey()
	a.mu.Lock()
	a.members[impostor.Public()] = &member{key: impostor.Public(), addr: OverlayAddress(b.pub), worlds: []string{world},
		mayHost: map[string]*bool{world: &no}, strict: map[string]bool{}}
	a.mu.Unlock()
	if got := fetchOutcome(t, a, b, world); got != "failed" {
		t.Fatalf("an address shared with a play-only member got the save: %s", got)
	}
}

// Send save to…: an offer for named PCs is served to those PCs only.
func TestOfferToNamedPCsOnly(t *testing.T) {
	yes := true
	for _, c := range []struct {
		to   func(guest string) []string
		want string
	}{
		{func(string) []string { return []string{"another-pc"} }, "failed"},
		{func(guest string) []string { return []string{"another-pc", guest} }, "done"},
		{func(string) []string { return nil }, "done"},
	} {
		a, b, world := twoEnginesMayHost(t, &yes)
		a.mu.Lock()
		guest := a.sessions[world].Peers[0].DeviceID
		a.mu.Unlock()
		src := filepath.Join(t.TempDir(), "save.zip")
		_ = os.WriteFile(src, []byte("a crew save"), 0o600)
		sha, size, err := a.OfferTo(world, src, c.to(guest))
		if err != nil {
			t.Fatal(err)
		}
		if err := b.Fetch(world, "dev-a", sha, size, filepath.Join(t.TempDir(), "in.zip")); err != nil {
			t.Fatal(err)
		}
		if got := waitTransfer(t, b, sha, c.want).State; got != c.want {
			t.Fatalf("to %v: %s, want %s", c.to(guest), got, c.want)
		}
	}
}

// A receiving PC learns that a save was sent to it without fetching any of it.
func TestProbeFindsOnlyOffersForThisPC(t *testing.T) {
	yes := true
	a, b, world := twoEnginesMayHost(t, &yes)
	a.mu.Lock()
	guest := a.sessions[world].Peers[0].DeviceID
	a.mu.Unlock()
	src := filepath.Join(t.TempDir(), "save.zip")
	_ = os.WriteFile(src, []byte("a crew save"), 0o600)
	sha, _, err := a.OfferTo(world, src, []string{"another-pc"})
	if err != nil {
		t.Fatal(err)
	}
	ctx := context.Background()
	deadline := time.Now().Add(20 * time.Second)
	for {
		from, err := b.Probe(ctx, world, sha, false)
		if err != nil {
			t.Fatal(err)
		}
		if from != "" {
			t.Fatalf("an offer for another PC was found by this one: %q", from)
		}
		if b.connectedCount(world) > 0 || time.Now().After(deadline) {
			break
		}
		time.Sleep(200 * time.Millisecond)
	}
	if _, _, err := a.OfferTo(world, src, []string{guest}); err != nil {
		t.Fatal(err)
	}
	for {
		from, err := b.Probe(ctx, world, sha, false)
		if err != nil {
			t.Fatal(err)
		}
		if from == "dev-a" {
			break
		}
		if time.Now().After(deadline) {
			t.Fatalf("the offer for this PC wasn't found: %q", from)
		}
		time.Sleep(200 * time.Millisecond)
	}
	if got := b.Status().Transfers; len(got) != 0 {
		t.Fatalf("a probe started a transfer: %+v", got)
	}
}

func (e *Engine) connectedCount(world string) int {
	e.mu.Lock()
	defer e.mu.Unlock()
	n := 0
	for _, m := range e.members {
		if m.connected && containsStr(m.worlds, world) {
			n++
		}
	}
	return n
}

// Start on a PC without the newest save asks the PC that has it; that PC's netd notes the request.
func TestRequestIsNotedForConnect(t *testing.T) {
	yes := true
	a, b, world := twoEnginesMayHost(t, &yes)
	a.mu.Lock()
	guest := a.sessions[world].Peers[0].DeviceID
	a.mu.Unlock()
	sha := strings.Repeat("ab", 32)
	deadline := time.Now().Add(20 * time.Second)
	for {
		if _, err := b.Probe(context.Background(), world, sha, true); err != nil {
			t.Fatal(err)
		}
		reqs := a.Status().Requests
		if len(reqs) == 1 && reqs[0].SHA256 == sha && reqs[0].DeviceID == guest && reqs[0].Worlds[0] == world {
			break
		}
		if time.Now().After(deadline) {
			t.Fatalf("no request noted: %+v", reqs)
		}
		time.Sleep(200 * time.Millisecond)
	}
	if _, err := b.Probe(context.Background(), world, strings.Repeat("cd", 32), false); err != nil {
		t.Fatal(err)
	}
	if reqs := a.Status().Requests; len(reqs) != 1 {
		t.Fatalf("a plain probe was noted as a request: %+v", reqs)
	}
}
