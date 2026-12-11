package main

import (
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
)

func networkHome(t *testing.T) string {
	t.Helper()
	home := t.TempDir()
	t.Setenv("SHAREVER_NETWORK_HOME", home)
	return home
}

// The netd key and the API token are kept with Windows DPAPI (current user): another Windows user or a copied
// file can't use them. Both stay the same across restarts.
func TestKeyAndTokenAreNotStoredInTheClear(t *testing.T) {
	if runtime.GOOS != "windows" {
		t.Skip("DPAPI is Windows-only")
	}
	home := networkHome(t)
	key, _, err := LoadOrCreateIdentity("PC")
	if err != nil {
		t.Fatal(err)
	}
	token, _, err := loadOrCreateAPIToken()
	if err != nil {
		t.Fatal(err)
	}
	idFile, _ := os.ReadFile(filepath.Join(home, "identity.json"))
	tokenFile, _ := os.ReadFile(filepath.Join(home, "api-token"))
	if strings.Contains(string(idFile), key.String()) {
		t.Error("identity.json holds the private key in the clear")
	}
	if strings.Contains(string(tokenFile), token) {
		t.Error("api-token holds the token in the clear")
	}
	if !strings.HasPrefix(string(tokenFile), dpapiPrefix) {
		t.Errorf("api-token isn't DPAPI-protected: %.12q", tokenFile)
	}
	again, _, err := LoadOrCreateIdentity("PC")
	if err != nil || again != key {
		t.Fatalf("the key changed after a restart: %v", err)
	}
	token2, _, err := loadOrCreateAPIToken()
	if err != nil || token2 != token {
		t.Fatalf("the token changed after a restart: %v", err)
	}
}

// Files an older netd wrote in the clear are read once and then kept protected: the overlay address and the
// token Connect knows don't change with the update.
func TestOldPlainFilesAreProtectedOnFirstRead(t *testing.T) {
	if runtime.GOOS != "windows" {
		t.Skip("DPAPI is Windows-only")
	}
	home := networkHome(t)
	old, _ := NewPrivateKey()
	_ = writeIdentityPlain(filepath.Join(home, "identity.json"), Identity{Name: "PC", PrivateKey: old.String()})
	plain := strings.Repeat("ab", 32)
	_ = os.WriteFile(filepath.Join(home, "api-token"), []byte(plain+"\n"), 0o600)
	key, _, err := LoadOrCreateIdentity("PC")
	if err != nil || key != old {
		t.Fatalf("the old key wasn't kept: %v", err)
	}
	token, _, err := loadOrCreateAPIToken()
	if err != nil || token != plain {
		t.Fatalf("the old token wasn't kept: %v", err)
	}
	idFile, _ := os.ReadFile(filepath.Join(home, "identity.json"))
	tokenFile, _ := os.ReadFile(filepath.Join(home, "api-token"))
	if strings.Contains(string(idFile), old.String()) || strings.Contains(string(tokenFile), plain) {
		t.Error("the old files are still in the clear after the first read")
	}
}

// A file DPAPI can't open (another Windows user's, or a damaged one) gives a fresh key and token, never a crash.
func TestUnreadableProtectedFilesStartFresh(t *testing.T) {
	if runtime.GOOS != "windows" {
		t.Skip("DPAPI is Windows-only")
	}
	home := networkHome(t)
	_ = os.WriteFile(filepath.Join(home, "identity.json"), []byte(`{"name":"PC","private_key":"`+dpapiPrefix+`AAAA"}`), 0o600)
	_ = os.WriteFile(filepath.Join(home, "api-token"), []byte(dpapiPrefix+"AAAA\n"), 0o600)
	if _, _, err := LoadOrCreateIdentity("PC"); err != nil {
		t.Fatalf("a damaged identity stopped netd: %v", err)
	}
	if token, _, err := loadOrCreateAPIToken(); err != nil || len(token) < 32 {
		t.Fatalf("a damaged token stopped netd: %v", err)
	}
}
