package main

import (
	"fmt"
	"os"
	"path/filepath"
	"testing"
	"time"
)

// 0.4.8: every save is offered while the world runs and its older package is deleted. Offers were never
// withdrawn, so after 8 saves Offer refused every new one and crew copies silently stopped.
func TestOffersOfDeletedOrOlderSavesMakeRoom(t *testing.T) {
	a, _, world := twoEngines(t)
	dir := t.TempDir()
	var paths []string
	for i := 0; i < maxOffers+3; i++ {
		path := filepath.Join(dir, fmt.Sprintf("save-%d.zip", i))
		if err := os.WriteFile(path, []byte(fmt.Sprintf("save number %d", i)), 0o600); err != nil {
			t.Fatal(err)
		}
		if _, _, err := a.Offer(world, path); err != nil {
			t.Fatalf("save %d: %v", i, err)
		}
		paths = append(paths, path)
		if i > 0 {
			os.Remove(paths[i-1]) // Connect keeps only the newest package
		}
	}
	a.mu.Lock()
	n := len(a.offers)
	a.mu.Unlock()
	if n > maxOffers {
		t.Fatalf("%d offers kept", n)
	}
	// Still full of live files: the oldest of the same world gives way.
	for i := 0; i < maxOffers+2; i++ {
		path := filepath.Join(dir, fmt.Sprintf("live-%d.zip", i))
		_ = os.WriteFile(path, []byte(fmt.Sprintf("live %d", i)), 0o600)
		if _, _, err := a.Offer(world, path); err != nil {
			t.Fatalf("live %d: %v", i, err)
		}
	}
}

// A download that never gets a byte (nobody offers the file any more) fails instead of waiting forever
// and holding one of the maxFetches slots; a finished one is forgotten later.
func TestADownloadNobodySendsGivesUp(t *testing.T) {
	_, b, world := twoEngines(t)
	b.idleTest = 300 * time.Millisecond
	sha := "ab" + fmt.Sprintf("%062d", 0)
	if err := b.Fetch(world, "nobody", sha, 10, filepath.Join(t.TempDir(), "in.zip")); err != nil {
		t.Fatal(err)
	}
	if got := waitTransfer(t, b, sha, "failed").State; got != "failed" {
		t.Fatalf("still %s", got)
	}
	b.mu.Lock()
	j := b.fetches[sha]
	j.mu.Lock()
	j.finished = time.Now().Add(-2 * fetchKeep)
	j.mu.Unlock()
	b.pruneFetchesLocked(time.Now())
	_, kept := b.fetches[sha]
	b.mu.Unlock()
	if kept {
		t.Fatal("a finished download was kept for good")
	}
}
