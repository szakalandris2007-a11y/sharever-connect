package main

import (
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"net/netip"
	"os"
	"path/filepath"
	"strings"

	"golang.org/x/crypto/curve25519"
)

// Overlay is the private address range used by Sharever Network.
// 10.77.0.0/16 keeps clear of Hamachi (25.0.0.0/8) and Tailscale (100.64.0.0/10).
var Overlay = netip.MustParsePrefix("10.77.0.0/16")

type Key [32]byte

func (k Key) String() string { return base64.StdEncoding.EncodeToString(k[:]) }
func (k Key) Hex() string    { return hex.EncodeToString(k[:]) }

func ParseKey(s string) (Key, error) {
	var k Key
	b, err := base64.StdEncoding.DecodeString(s)
	if err != nil || len(b) != 32 {
		return k, errors.New("invalid key")
	}
	copy(k[:], b)
	return k, nil
}

func NewPrivateKey() (Key, error) {
	var k Key
	if _, err := rand.Read(k[:]); err != nil {
		return k, err
	}
	k[0] &= 248
	k[31] = (k[31] & 127) | 64
	return k, nil
}

func (k Key) Public() Key {
	var pub Key
	out, _ := curve25519.X25519(k[:], curve25519.Basepoint)
	copy(pub[:], out)
	return pub
}

// OverlayAddress derives a stable member address from the public key.
// The prototype has no coordination server yet, so the address must be computable by every peer.
func OverlayAddress(pub Key) netip.Addr {
	h := sha256.Sum256(pub[:])
	base := Overlay.Addr().As4()
	base[2] = h[0]
	base[3] = 1 + h[1]%254 // never .0 or .255
	if base[2] == 255 && base[3] == 254 {
		base[3] = 253
	}
	return netip.AddrFrom4(base)
}

type Identity struct {
	Name       string `json:"name"`
	PrivateKey string `json:"private_key"`
}

func identityPath() (string, error) {
	if p := os.Getenv("SHAREVER_NETWORK_HOME"); p != "" {
		return filepath.Join(p, "identity.json"), nil
	}
	dir, err := os.UserConfigDir()
	if err != nil {
		return "", err
	}
	return filepath.Join(dir, "Sharever", "Network", "identity.json"), nil
}

// LoadOrCreateIdentity keeps one key pair per Windows user so the overlay address never changes.
func LoadOrCreateIdentity(name string) (Key, string, error) {
	path, err := identityPath()
	if err != nil {
		return Key{}, "", err
	}
	if b, err := os.ReadFile(path); err == nil {
		var id Identity
		if err := json.Unmarshal(b, &id); err != nil {
			return Key{}, "", fmt.Errorf("read %s: %w", path, err)
		}
		secret, plain, err := openSecret(id.PrivateKey, identityEntropy)
		if err == nil {
			k, err := ParseKey(secret)
			if err != nil {
				return Key{}, "", fmt.Errorf("read %s: %w", path, err)
			}
			id.PrivateKey = secret
			if name != "" && name != id.Name {
				id.Name = name
				plain = true
			}
			if plain { // an older netd's file in the clear, or a new name: keep it protected from now on
				_ = writeIdentity(path, id)
			}
			return k, id.Name, nil
		}
		// DPAPI can't open it (another Windows user's file, or a damaged one): this PC gets a new key below.
		if name == "" {
			name = id.Name
		}
	}
	k, err := NewPrivateKey()
	if err != nil {
		return Key{}, "", err
	}
	if name == "" {
		name, _ = os.Hostname()
	}
	if err := writeIdentity(path, Identity{Name: name, PrivateKey: k.String()}); err != nil {
		return Key{}, "", err
	}
	return k, name, nil
}

// writeIdentity keeps the private key DPAPI-protected (secrets.go).
func writeIdentity(path string, id Identity) error {
	sealed, err := sealSecret(id.PrivateKey, identityEntropy)
	if err != nil {
		return err
	}
	id.PrivateKey = sealed
	return writeIdentityPlain(path, id)
}

func writeIdentityPlain(path string, id Identity) error {
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return err
	}
	b, _ := json.MarshalIndent(id, "", "  ")
	return os.WriteFile(path, b, 0o600)
}

// Invite is what two members exchange in the prototype. Later sharever.app distributes it.
type Invite struct {
	Version   int      `json:"v"`
	Name      string   `json:"n"`
	PublicKey string   `json:"k"`
	Endpoints []string `json:"e"` // candidate UDP endpoints, best first
}

const invitePrefix = "SHN1."

func (i Invite) Encode() string {
	b, _ := json.Marshal(i)
	return invitePrefix + base64.RawURLEncoding.EncodeToString(b)
}

func DecodeInvite(s string) (Invite, Key, error) {
	var inv Invite
	s = strings.TrimSpace(s)
	if !strings.HasPrefix(s, invitePrefix) {
		return inv, Key{}, errors.New("not a Sharever Network code (it starts with SHN1.)")
	}
	b, err := base64.RawURLEncoding.DecodeString(strings.TrimPrefix(s, invitePrefix))
	if err != nil {
		return inv, Key{}, errors.New("the code is damaged; copy the whole line again")
	}
	if err := json.Unmarshal(b, &inv); err != nil || inv.Version != 1 {
		return inv, Key{}, errors.New("the code is damaged or from a newer version")
	}
	k, err := ParseKey(inv.PublicKey)
	if err != nil {
		return inv, Key{}, err
	}
	for _, e := range inv.Endpoints {
		if _, err := netip.ParseAddrPort(e); err != nil {
			return inv, Key{}, fmt.Errorf("bad endpoint %q in code", e)
		}
	}
	if len(inv.Name) > 64 {
		inv.Name = inv.Name[:64]
	}
	return inv, k, nil
}
