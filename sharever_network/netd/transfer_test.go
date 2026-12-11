package main

import (
	"bytes"
	"crypto/rand"
	"fmt"
	"net"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func freeUDPPort(t *testing.T) int {
	c, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatal(err)
	}
	defer c.Close()
	return c.LocalAddr().(*net.UDPAddr).Port
}

// twoEngines connects a host and a guest over loopback in one world.
func twoEngines(t *testing.T) (*Engine, *Engine, string) {
	t.Helper()
	pa, _ := NewPrivateKey()
	pb, _ := NewPrivateKey()
	portA, portB := freeUDPPort(t), freeUDPPort(t)
	a, err := NewEngine(EngineConfig{AllowLoopback: true, Port: portA}, pa, "A")
	if err != nil {
		t.Fatal(err)
	}
	b, err := NewEngine(EngineConfig{AllowLoopback: true, Port: portB}, pb, "B")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { a.Close(); b.Close() })
	world := "w1"
	pA := PeerSpec{DeviceID: "dev-a", Role: "host", PublicKey: pa.Public().String(),
		Endpoints: []string{fmt.Sprintf("127.0.0.1:%d", portA)}, Ports: []uint16{47901}}
	pB := PeerSpec{DeviceID: "dev-b", Role: "guest", PublicKey: pb.Public().String(),
		Endpoints: []string{fmt.Sprintf("127.0.0.1:%d", portB)}}
	if err := a.SetSession(SessionSpec{WorldID: world, Role: "host", Ports: []uint16{47901}, Peers: []PeerSpec{pB}}); err != nil {
		t.Fatal(err)
	}
	if err := b.SetSession(SessionSpec{WorldID: world, Role: "guest", PortMap: "47911=47901", Peers: []PeerSpec{pA}}); err != nil {
		t.Fatal(err)
	}
	return a, b, world
}

func waitTransfer(t *testing.T, e *Engine, sha string, want string) TransferStatus {
	t.Helper()
	deadline := time.Now().Add(30 * time.Second)
	for time.Now().Before(deadline) {
		for _, tr := range e.Status().Transfers {
			if tr.SHA256 == sha && tr.Direction == "receive" && (tr.State == want || tr.State == "failed" || tr.State == "done") {
				return tr
			}
		}
		time.Sleep(50 * time.Millisecond)
	}
	t.Fatalf("transfer %s never reached %s: %+v", sha[:8], want, e.Status().Transfers)
	return TransferStatus{}
}

func TestTransferSnapshotBetweenMembers(t *testing.T) {
	a, b, world := twoEngines(t)
	dir := t.TempDir()
	data := make([]byte, 3<<20+12345)
	_, _ = rand.Read(data)
	src := filepath.Join(dir, "snapshot.zip")
	_ = os.WriteFile(src, data, 0o600)
	sha, size, err := a.Offer(world, src)
	if err != nil {
		t.Fatal(err)
	}
	// Resume: a correct first half is already on disk from an earlier, broken attempt.
	dest := filepath.Join(dir, "in", "world.zip")
	_ = os.MkdirAll(filepath.Dir(dest), 0o700)
	_ = os.WriteFile(dest+".part", data[:len(data)/2], 0o600)
	if err := b.Fetch(world, "dev-a", sha, size, dest); err != nil {
		t.Fatal(err)
	}
	if tr := waitTransfer(t, b, sha, "done"); tr.State != "done" {
		t.Fatalf("transfer ended %s: %s", tr.State, tr.Error)
	}
	got, _ := os.ReadFile(dest)
	if !bytes.Equal(got, data) {
		t.Fatal("received file differs")
	}
	if _, err := os.Stat(dest + ".part"); !os.IsNotExist(err) {
		t.Error(".part file left behind")
	}

	// A corrupt partial file is detected by the checksum and discarded.
	dest2 := filepath.Join(dir, "in", "world2.zip")
	bad := append([]byte{}, data[:1000]...)
	bad[10] ^= 0xff
	_ = os.WriteFile(dest2+".part", bad, 0o600)
	a.CancelTransfer(sha)
	sha2, _, _ := a.Offer(world, src)
	b.mu.Lock()
	delete(b.fetches, sha2)
	b.mu.Unlock()
	if err := b.Fetch(world, "dev-a", sha2, size, dest2); err != nil {
		t.Fatal(err)
	}
	if tr := waitTransfer(t, b, sha2, "failed"); tr.State != "failed" {
		t.Fatalf("corrupt resume was not caught: %s", tr.State)
	}
	if _, err := os.Stat(dest2 + ".part"); !os.IsNotExist(err) {
		t.Error("corrupt .part should be removed")
	}
	if _, err := os.Stat(dest2); !os.IsNotExist(err) {
		t.Error("a file that failed its check must never be moved into place")
	}

	// The next try starts again from byte 0 and arrives intact (Connect retries once after a mismatch).
	b.mu.Lock()
	delete(b.fetches, sha2)
	b.mu.Unlock()
	if err := b.Fetch(world, "dev-a", sha2, size, dest2); err != nil {
		t.Fatal(err)
	}
	if tr := waitTransfer(t, b, sha2, "done"); tr.State != "done" {
		t.Fatalf("the clean retry ended %s: %s", tr.State, tr.Error)
	}
	if got, _ := os.ReadFile(dest2); !bytes.Equal(got, data) {
		t.Fatal("the clean retry differs")
	}
}

func TestTransferRefusesUnknownAndOutsiders(t *testing.T) {
	a, b, world := twoEngines(t)
	dir := t.TempDir()
	src := filepath.Join(dir, "s.bin")
	_ = os.WriteFile(src, []byte("hello world"), 0o600)
	if _, _, err := a.Offer("other-world", src); err == nil {
		t.Error("offer accepted for a world without a session")
	}
	// Unknown sha: the sender refuses, the download fails instead of retrying forever.
	unknown := fmt.Sprintf("%064x", 1)
	if err := b.Fetch(world, "dev-a", unknown, 11, filepath.Join(dir, "x")); err != nil {
		t.Fatal(err)
	}
	if tr := waitTransfer(t, b, unknown, "failed"); tr.State != "failed" {
		t.Fatalf("unknown file: %s", tr.State)
	}
	if err := b.Fetch(world, "dev-a", "zz", 11, filepath.Join(dir, "x")); err == nil {
		t.Error("bad sha accepted")
	}
	if err := b.Fetch(world, "dev-a", unknown, 11, "relative/path"); err == nil {
		t.Error("relative destination accepted")
	}
}
