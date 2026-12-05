package main

// Relay tickets: proof from sharever.app that a member may use the Sharever Relay for a world.
//
//	SHT1.<base64url(payload JSON)>.<base64url(HMAC-SHA256(key, payload JSON))>
//	payload = {"v":1,"k":"<WireGuard public key, base64>","w":"<world id>","exp":<unix seconds>}
//
// sharever.app mints a ticket on every network/announce it accepts; Connect hands it to netd
// in PUT /v1/session; netd sends it in its relay hello. The relay checks the signature, the
// key and the expiry, and forwards only between members that share a world.
// The relay and the site share one secret key; the relay runs open when it has none.

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"os"
	"strings"
	"time"
)

const (
	ticketPrefix = "SHT1."
	ticketSkew   = 2 * time.Minute
	maxTickets   = 4
	maxTicketLen = 400
)

type ticketPayload struct {
	V   int    `json:"v"`
	K   string `json:"k"`
	W   string `json:"w"`
	Exp int64  `json:"exp"`
}

func mintTicket(key []byte, pub Key, world string, exp time.Time) string {
	body, _ := json.Marshal(ticketPayload{V: 1, K: pub.String(), W: world, Exp: exp.Unix()})
	mac := hmac.New(sha256.New, key)
	mac.Write(body)
	enc := base64.RawURLEncoding
	return ticketPrefix + enc.EncodeToString(body) + "." + enc.EncodeToString(mac.Sum(nil))
}

// verifyTicket returns the world the ticket grants and when it expires.
func verifyTicket(key []byte, t string, pub Key, now time.Time) (string, time.Time, error) {
	rest, ok := strings.CutPrefix(t, ticketPrefix)
	if !ok || len(t) > maxTicketLen {
		return "", time.Time{}, errors.New("not a ticket")
	}
	b64, sig64, ok := strings.Cut(rest, ".")
	if !ok {
		return "", time.Time{}, errors.New("malformed ticket")
	}
	enc := base64.RawURLEncoding
	body, err1 := enc.DecodeString(b64)
	sig, err2 := enc.DecodeString(sig64)
	if err1 != nil || err2 != nil {
		return "", time.Time{}, errors.New("malformed ticket")
	}
	mac := hmac.New(sha256.New, key)
	mac.Write(body)
	if !hmac.Equal(sig, mac.Sum(nil)) {
		return "", time.Time{}, errors.New("bad signature")
	}
	var p ticketPayload
	if err := json.Unmarshal(body, &p); err != nil || p.V != 1 || p.W == "" {
		return "", time.Time{}, errors.New("bad payload")
	}
	if p.K != pub.String() {
		return "", time.Time{}, errors.New("ticket is for another key")
	}
	exp := time.Unix(p.Exp, 0)
	if now.After(exp.Add(ticketSkew)) {
		return "", time.Time{}, errors.New("ticket expired")
	}
	return p.W, exp.Add(ticketSkew), nil
}

// loadRelayKey reads the shared secret (hex, at least 32 bytes) from a file.
func loadRelayKey(path string) ([]byte, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	key, err := hex.DecodeString(strings.TrimSpace(string(raw)))
	if err != nil || len(key) < 32 {
		return nil, errors.New("relay key must be at least 32 bytes, hex encoded")
	}
	return key, nil
}

// cmdRelayTicket mints a ticket by hand (operations and tests; sharever.app does this in production).
func cmdRelayTicket(args []string) int {
	fs := flag.NewFlagSet("relay-ticket", flag.ExitOnError)
	keyFile := fs.String("key-file", "", "file with the relay key (hex)")
	pub := fs.String("pub", "", "member public key (base64)")
	world := fs.String("world", "", "world id")
	ttl := fs.Duration("ttl", 2*time.Hour, "validity")
	_ = fs.Parse(args)
	key, err := loadRelayKey(*keyFile)
	if err != nil {
		fmt.Fprintln(os.Stderr, "Error:", err)
		return 1
	}
	k, err := ParseKey(*pub)
	if err != nil || *world == "" {
		fmt.Fprintln(os.Stderr, "Error: --pub and --world are required")
		return 2
	}
	fmt.Println(mintTicket(key, k, *world, time.Now().Add(*ttl)))
	return 0
}
