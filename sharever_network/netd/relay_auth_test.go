package main

import "testing"

func TestRelayRefusesToRunOpenByDefault(t *testing.T) {
	if err := relayAuthMode("", false); err == nil {
		t.Fatal("an open relay started without --insecure-open")
	}
	if err := relayAuthMode("/etc/sharever-relay/auth.key", true); err == nil {
		t.Fatal("key and --insecure-open together were accepted")
	}
	if err := relayAuthMode("/etc/sharever-relay/auth.key", false); err != nil {
		t.Fatal(err)
	}
	if err := relayAuthMode("", true); err != nil {
		t.Fatal(err)
	}
}

func TestRelayCommandExitsWithoutAKey(t *testing.T) {
	if code := cmdRelay([]string{"--listen", "127.0.0.1:0"}); code != 2 {
		t.Fatalf("cmdRelay without a key returned %d, want 2", code)
	}
}
