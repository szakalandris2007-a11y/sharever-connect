package main

// Local API for Sharever Connect on http://127.0.0.1:47771
//
//	GET    /v1/status     status (no token needed, read-only)
//	GET    /v1/identity   key, overlay address and current endpoints to announce   (token)
//	PUT    /v1/session    add or update one world's session: world, role, peers  (token)
//	DELETE /v1/session    leave one world (?worldId=…) or every world             (token)
//	POST   /v1/transfers/offer  {worldId, path, to?} -> {sha256, size}            (token)
//	POST   /v1/transfers/probe  {worldId, sha256, request?} -> {from}  who offers it to me (token)
//	POST   /v1/transfers/fetch  {worldId, from, sha256, size, destPath}           (token)
//	DELETE /v1/transfers/{sha256}  withdraw an offer / stop a download           (token)
//
// Several sessions can run at once (at most 4), e.g. hosting your own world
// while visiting a friend's; the guest then needs a portMap for its mirror.
//
// The token is in api-token next to identity.json (%APPDATA%\Sharever\Network),
// readable only by the Windows user. Send it as "Authorization: Bearer <token>".
// Requests with an Origin header are refused so web pages cannot use the API.

import (
	"context"
	"crypto/rand"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"errors"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"
)

const apiAddress = "127.0.0.1:47771"

type MemberStatus struct {
	Name          string       `json:"name"`
	DeviceID      string       `json:"deviceId,omitempty"`
	Role          string       `json:"role,omitempty"`
	Worlds        []string     `json:"worlds,omitempty"`
	Address       string       `json:"address"`
	State         string       `json:"state"` // "connected" | "searching" | "reconnecting"
	Endpoint      string       `json:"endpoint,omitempty"`
	Path          string       `json:"path,omitempty"` // "direct" | "relay"
	LastHandshake string       `json:"last_handshake,omitempty"`
	ConnectedSec  int64        `json:"connectedSec,omitempty"`
	Quality       *LinkQuality `json:"quality,omitempty"`
	BytesSent     uint64       `json:"bytes_sent"`
	BytesReceived uint64       `json:"bytes_received"`
}

type Status struct {
	Version         string           `json:"version"`
	API             int              `json:"api"` // apiLevel: Connect replaces a running netd with a lower one
	Mode            string           `json:"mode"` // "lan" (virtual adapter) | "mirror" (driverless)
	AdapterUp       bool             `json:"adapter_up"`
	Adapter         string           `json:"adapter"`
	Name            string           `json:"name"`
	Address         string           `json:"address"`
	Network         string           `json:"network"`
	PublicKey       string           `json:"publicKey,omitempty"`
	Endpoints       []string         `json:"endpoints,omitempty"`
	RelayRegistered bool             `json:"relayRegistered,omitempty"`
	RelayRejected   bool             `json:"relayRejected,omitempty"`
	UptimeSec       int64            `json:"uptimeSec,omitempty"`
	Session         *SessionStatus   `json:"session,omitempty"` // newest world; see sessions
	Sessions        []SessionStatus  `json:"sessions"`
	Members         []MemberStatus   `json:"members"`
	Transfers       []TransferStatus `json:"transfers"`
	Requests        []SaveRequest    `json:"requests,omitempty"` // members that asked for a save (Start on their PC)
	Broadcasts      uint64           `json:"lan_broadcasts_forwarded"`
}

type statusBoard struct {
	mu sync.Mutex
	s  Status
}

func (b *statusBoard) set(s Status) { b.mu.Lock(); b.s = s; b.mu.Unlock() }

func localOnly(w http.ResponseWriter, r *http.Request) bool {
	// Browsers must not reach this: refuse anything that is not a plain local client.
	if r.Header.Get("Origin") != "" || (r.Host != apiAddress && r.Host != "localhost:47771") {
		http.Error(w, "forbidden", http.StatusForbidden)
		return false
	}
	return true
}

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(v)
}

// serve exposes the read-only status for "up" mode, behind the same per-user token as "serve".
func (b *statusBoard) serve() {
	token, _, err := loadOrCreateAPIToken()
	if err != nil {
		return // no token, no API; the tunnel still works
	}
	ln, err := net.Listen("tcp4", apiAddress)
	if err != nil {
		return // another instance owns the API; the tunnel still works
	}
	mux := http.NewServeMux()
	mux.HandleFunc("GET /v1/status", func(w http.ResponseWriter, r *http.Request) {
		if !localOnly(w, r) {
			return
		}
		got, ok := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
		if !ok || subtle.ConstantTimeCompare([]byte(got), []byte(token)) != 1 {
			writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "unauthorized"})
			return
		}
		b.mu.Lock()
		s := b.s
		b.mu.Unlock()
		writeJSON(w, http.StatusOK, s)
	})
	srv := &http.Server{Handler: mux, ReadHeaderTimeout: 3 * time.Second}
	go srv.Serve(ln)
}

// loadOrCreateAPIToken keeps one random token per Windows user next to identity.json.
func loadOrCreateAPIToken() (string, string, error) {
	idPath, err := identityPath()
	if err != nil {
		return "", "", err
	}
	path := filepath.Join(filepath.Dir(idPath), "api-token")
	if b, err := os.ReadFile(path); err == nil {
		if t, plain, err := openSecret(strings.TrimSpace(string(b)), tokenEntropy); err == nil && len(t) >= 32 {
			if plain { // an older netd's token in the clear: the same token, protected from now on
				if sealed, err := sealSecret(t, tokenEntropy); err == nil {
					_ = os.WriteFile(path, []byte(sealed+"\n"), 0o600)
				}
			}
			return t, path, nil
		}
	}
	raw := make([]byte, 32)
	if _, err := rand.Read(raw); err != nil {
		return "", "", err
	}
	t := hex.EncodeToString(raw)
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return "", "", err
	}
	sealed, err := sealSecret(t, tokenEntropy)
	if err != nil {
		return "", "", err
	}
	if err := os.WriteFile(path, []byte(sealed+"\n"), 0o600); err != nil {
		return "", "", err
	}
	return t, path, nil
}

func decodeJSON(w http.ResponseWriter, r *http.Request, v any) bool {
	dec := json.NewDecoder(http.MaxBytesReader(w, r.Body, 64<<10))
	dec.DisallowUnknownFields()
	if err := dec.Decode(v); err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid_request", "detail": err.Error()})
		return false
	}
	return true
}

func transferError(w http.ResponseWriter, err error) {
	code := http.StatusInternalServerError
	if errors.Is(err, errTransfer) || errors.Is(err, os.ErrNotExist) {
		code = http.StatusBadRequest
	}
	writeJSON(w, code, map[string]string{"error": "invalid_request", "detail": err.Error()})
}

// controlHandler is the full API used by "serve" mode.
func controlHandler(e *Engine, token string) http.Handler {
	authed := func(h http.HandlerFunc) http.HandlerFunc {
		return func(w http.ResponseWriter, r *http.Request) {
			if !localOnly(w, r) {
				return
			}
			got, ok := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
			if !ok || subtle.ConstantTimeCompare([]byte(got), []byte(token)) != 1 {
				writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "unauthorized"})
				return
			}
			h(w, r)
		}
	}
	mux := http.NewServeMux()
	// Status lists friends, their worlds and transfers: only the user's own Connect may read it.
	mux.HandleFunc("GET /v1/status", authed(func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, e.Status())
	}))
	mux.HandleFunc("GET /v1/identity", authed(func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, e.Identity())
	}))
	mux.HandleFunc("PUT /v1/session", authed(func(w http.ResponseWriter, r *http.Request) {
		var s SessionSpec
		dec := json.NewDecoder(http.MaxBytesReader(w, r.Body, 64<<10))
		dec.DisallowUnknownFields()
		if err := dec.Decode(&s); err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid_request", "detail": err.Error()})
			return
		}
		if err := e.SetSession(s); err != nil {
			code := http.StatusInternalServerError
			if errors.Is(err, errSession) {
				code = http.StatusBadRequest
			}
			writeJSON(w, code, map[string]string{"error": "invalid_request", "detail": err.Error()})
			return
		}
		writeJSON(w, http.StatusOK, e.Status())
	}))
	mux.HandleFunc("POST /v1/transfers/offer", authed(func(w http.ResponseWriter, r *http.Request) {
		var req struct {
			WorldID string   `json:"worldId"`
			Path    string   `json:"path"`
			To      []string `json:"to"`
		}
		if !decodeJSON(w, r, &req) {
			return
		}
		if len(req.To) > 16 {
			writeJSON(w, http.StatusBadRequest, map[string]string{"error": "at most 16 devices"})
			return
		}
		sha, size, err := e.OfferTo(req.WorldID, req.Path, req.To)
		if err != nil {
			transferError(w, err)
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{"sha256": sha, "size": size})
	}))
	mux.HandleFunc("POST /v1/transfers/probe", authed(func(w http.ResponseWriter, r *http.Request) {
		var req struct {
			WorldID string `json:"worldId"`
			SHA256  string `json:"sha256"`
			Request bool   `json:"request"`
		}
		if !decodeJSON(w, r, &req) {
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), 30*time.Second)
		defer cancel()
		from, err := e.Probe(ctx, req.WorldID, req.SHA256, req.Request)
		if err != nil {
			transferError(w, err)
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{"from": from})
	}))
	mux.HandleFunc("POST /v1/transfers/fetch", authed(func(w http.ResponseWriter, r *http.Request) {
		var req struct {
			WorldID  string `json:"worldId"`
			From     string `json:"from"`
			SHA256   string `json:"sha256"`
			Size     int64  `json:"size"`
			DestPath string `json:"destPath"`
		}
		if !decodeJSON(w, r, &req) {
			return
		}
		if err := e.Fetch(req.WorldID, req.From, req.SHA256, req.Size, req.DestPath); err != nil {
			transferError(w, err)
			return
		}
		writeJSON(w, http.StatusAccepted, map[string]any{"sha256": strings.ToLower(req.SHA256)})
	}))
	mux.HandleFunc("DELETE /v1/transfers/{sha}", authed(func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, map[string]bool{"ok": e.CancelTransfer(r.PathValue("sha"))})
	}))
	mux.HandleFunc("DELETE /v1/session", authed(func(w http.ResponseWriter, r *http.Request) {
		e.ClearSession(r.URL.Query().Get("worldId")) // no worldId: leave every world
		writeJSON(w, http.StatusOK, map[string]bool{"ok": true})
	}))
	return mux
}
