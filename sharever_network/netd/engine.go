package main

// Engine is the long-running Sharever Network core used by "serve" mode.
//
// It owns one WireGuard device (driverless: gVisor netstack, no administrator)
// for the whole life of the process. Sharever Connect drives it through the
// local control API: it pushes a session (world, role, peers fetched from
// sharever.app) and reads status. Sessions can be replaced or cleared at any
// time without restarting the tunnel; peers that stay in the session keep
// their links.

import (
	"context"
	"crypto/rand"
	"encoding/binary"
	"errors"
	"fmt"
	"net"
	"net/netip"
	"slices"
	"sort"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"golang.zx2c4.com/wireguard/conn"
	"golang.zx2c4.com/wireguard/device"
	"golang.zx2c4.com/wireguard/tun/netstack"
)

const (
	maxPeers        = 16
	handshakeFresh  = 3 * time.Minute
	rotateEvery     = 7 * time.Second
	pingEvery       = 5 * time.Second
	pingWindow      = 12 // samples kept for loss and jitter
	stunEvery       = 25 * time.Second
	localEPsEvery   = 30 * time.Second
	defaultGamePort = "7777,7778,27015"
)

type EngineConfig struct {
	Name       string
	Port       int
	Relay      netip.AddrPort // invalid = no relay
	ForceRelay bool
	Tag        string
	Logf       func(format string, args ...any)
	// Reserved: UDP ports a game server on this PC uses or may use (e.g. 7777,7778,27015).
	// A guest mirror without an explicit portMap never binds them; it moves aside instead.
	Reserved []uint16
	// Tests only: accept 127.0.0.1 endpoints so two engines can meet on one machine.
	AllowLoopback bool
	// TransferRoot: the only folder files may be offered from or downloaded into (Connect's handover
	// folder). Empty: any absolute path (tests, older Connect). Links and junctions below it are refused.
	TransferRoot string
}

// PeerSpec is one member as sharever.app reports it (connect_network_peers).
type PeerSpec struct {
	DeviceID    string   `json:"deviceId"`
	DisplayName string   `json:"displayName"`
	Role        string   `json:"role"`
	PublicKey   string   `json:"publicKey"`
	Endpoints   []string `json:"endpoints"`
	Ports       []uint16 `json:"ports,omitempty"`
	// MayHost is sharever.app's word on whether this PC may host the world (crew that can host). Offered
	// saves go only to PCs with MayHost true. nil: refused when the session is StrictHosts (sharever.app
	// speaks 2.12, which always says); otherwise (an older sharever.app) the old rule, any member of the world.
	MayHost *bool `json:"mayHost,omitempty"`
}

// SessionSpec is what Connect pushes with PUT /v1/session.
type SessionSpec struct {
	WorldID string `json:"worldId"`
	Role    string `json:"role"` // "host" | "guest"
	// Host: UDP ports of the local world to share. Guest: ignored.
	Ports []uint16 `json:"ports,omitempty"`
	// Guest only, optional: "local=host" pairs when a port is taken on this PC, e.g. "17777=7777,27016=27015".
	PortMap string     `json:"portMap,omitempty"`
	Tag     *string    `json:"tag,omitempty"`
	Peers   []PeerSpec `json:"peers"`
	// Relay ticket from sharever.app's network/announce answer (SHT1.…); needed when the relay requires tickets.
	RelayTicket string `json:"relayTicket,omitempty"`
	// StrictHosts: sharever.app names mayHost on every peer (contract 2.12), so a peer without it may not
	// fetch an offered save. Connect sets it from the site's contract minor.
	StrictHosts bool `json:"strictHosts,omitempty"`
}

type member struct {
	spec      PeerSpec // as listed by the first session that has this member
	worlds    []string
	mayHost   map[string]*bool // by world id: PeerSpec.MayHost as that world's session lists it
	strict    map[string]bool  // by world id: that world's session is StrictHosts
	key       Key
	addr      netip.Addr
	endpoints []string
	next      int
	tried     time.Time
	connected bool
	since     time.Time
	everUp    bool
	stats     peerStats

	pingMu   sync.Mutex
	rtts     []time.Duration // 0 = lost
	pinging  bool
	lastPing time.Time

	probed     time.Time     // last direct probe while on the relay
	probeGap   time.Duration // grows after failed direct switches
	switchedAt time.Time     // direct switch to verify
	switchRx   uint64
}

type Engine struct {
	relayPace pacer // file transfers sent through the relay share this budget
	cfg       EngineConfig
	priv      Key
	pub       Key
	self      netip.Addr
	name      string

	bind *RelayBind
	dev  *device.Device
	tnet *netstack.Net

	mu       sync.Mutex
	sessions map[string]*SessionSpec // by world id; a PC can host one world and visit another
	order    []string                // world ids in the order they were first set
	members  map[Key]*member
	fwds     map[string]*fwdState // by world id
	offers   map[string]*offer    // by sha256
	requests map[string]saveRequest // "sha device" -> a member asked for a file this PC doesn't offer it
	fetches  map[string]*fetchJob // by sha256
	idleTest time.Duration        // tests only: replaces fetchIdleLimit
	localEPs []string
	started  time.Time
	probes   map[[8]byte]sentProbe

	stop     chan struct{}
	stopOnce sync.Once
	wg       sync.WaitGroup
}

func NewEngine(cfg EngineConfig, priv Key, name string) (*Engine, error) {
	if cfg.Logf == nil {
		cfg.Logf = func(string, ...any) {}
	}
	if cfg.Tag == "" {
		cfg.Tag = " [Sharever]"
	}
	e := &Engine{cfg: cfg, priv: priv, pub: priv.Public(), name: name,
		members: map[Key]*member{}, sessions: map[string]*SessionSpec{}, fwds: map[string]*fwdState{},
		offers: map[string]*offer{}, requests: map[string]saveRequest{}, fetches: map[string]*fetchJob{}, probes: map[[8]byte]sentProbe{},
		stop: make(chan struct{}), started: time.Now()}
	e.self = OverlayAddress(e.pub)

	tunDev, tnet, err := netstack.CreateNetTUN([]netip.Addr{e.self}, nil, mtu)
	if err != nil {
		return nil, fmt.Errorf("start network: %w", err)
	}
	e.tnet = tnet
	if err := tuneTunnelTCP(tnet); err != nil {
		cfg.Logf("%v", err)
	}
	e.bind = NewRelayBind(newInnerBind(), cfg.Relay, e.pub)
	allow := func(k Key) bool {
		if cfg.ForceRelay {
			return false
		}
		e.mu.Lock()
		defer e.mu.Unlock()
		_, ok := e.members[k]
		return ok
	}
	e.bind.allowProbe.Store(&allow)
	e.dev = device.NewDevice(tunDev, e.bind, device.NewLogger(device.LogLevelError, "wireguard: "))
	if err := e.dev.IpcSet(fmt.Sprintf("private_key=%s\nlisten_port=%d\nreplace_peers=true\n", priv.Hex(), cfg.Port)); err != nil {
		e.dev.Close()
		return nil, fmt.Errorf("UDP port %d: %w", cfg.Port, err)
	}
	if err := e.dev.Up(); err != nil {
		e.dev.Close()
		return nil, fmt.Errorf("tunnel start: %w", err)
	}
	e.localEPs = localEndpoints(cfg.Port)
	// Learn the public address before Connect's first announce, otherwise friends
	// only get LAN candidates and settle on the relay although a direct link works.
	if cfg.Relay.IsValid() {
		for i := 0; i < 8; i++ {
			e.bind.ProbePublic()
			if waitPublic(e.bind, 250*time.Millisecond) {
				break
			}
		}
	}
	e.wg.Add(2)
	go e.loop()
	go e.pongLoop()
	go e.serveTransfers()
	return e, nil
}

func waitPublic(b *RelayBind, d time.Duration) bool {
	end := time.Now().Add(d)
	for time.Now().Before(end) {
		if p, _ := b.Public(); p.IsValid() {
			return true
		}
		time.Sleep(20 * time.Millisecond)
	}
	return false
}

func (e *Engine) Close() {
	e.stopOnce.Do(func() {
		close(e.stop)
		e.wg.Wait()
		e.mu.Lock()
		for w, f := range e.fwds {
			closeAll(f.fs)
			delete(e.fwds, w)
		}
		e.mu.Unlock()
		e.dev.Close()
	})
}

// Identity is what Connect announces to sharever.app (connect_network_announce).
type IdentityInfo struct {
	Name      string   `json:"name"`
	PublicKey string   `json:"publicKey"`
	Address   string   `json:"address"`
	Port      int      `json:"port"`
	Endpoints []string `json:"endpoints"` // best first, at most 8
	Relay     string   `json:"relay,omitempty"`
	RelayUp   bool     `json:"relayRegistered"`
	RelayNo   bool     `json:"relayRejected,omitempty"` // the relay wants a (fresh) ticket
}

func (e *Engine) Identity() IdentityInfo {
	e.mu.Lock()
	eps := slices.Clone(e.localEPs)
	e.mu.Unlock()
	if pub, seen := e.bind.Public(); pub.IsValid() && time.Since(seen) < 3*stunEvery {
		eps = append(eps, pub.String())
	}
	if len(eps) > 8 {
		eps = eps[:8]
	}
	id := IdentityInfo{Name: e.name, PublicKey: e.pub.String(), Address: e.self.String(),
		Port: e.cfg.Port, Endpoints: eps, RelayUp: e.bind.Registered(), RelayNo: e.bind.Rejected()}
	if e.cfg.Relay.IsValid() {
		id.Relay = e.cfg.Relay.String()
	}
	if id.Endpoints == nil {
		id.Endpoints = []string{}
	}
	return id
}

var errSession = errors.New("invalid session")

func validateSession(s *SessionSpec) error {
	if s.Role != "host" && s.Role != "guest" {
		return fmt.Errorf("%w: role must be host or guest", errSession)
	}
	if s.WorldID == "" || len(s.WorldID) > 64 {
		return fmt.Errorf("%w: worldId is required", errSession)
	}
	if len(s.Peers) > maxPeers {
		return fmt.Errorf("%w: at most %d peers", errSession, maxPeers)
	}
	if s.Role == "host" && len(s.Ports) == 0 {
		return fmt.Errorf("%w: a host must share at least one port", errSession)
	}
	if len(s.Ports) > 8 {
		return fmt.Errorf("%w: at most 8 ports", errSession)
	}
	for _, p := range s.Ports {
		if p == 0 {
			return fmt.Errorf("%w: port 0", errSession)
		}
	}
	if s.Role == "guest" {
		hosts := 0
		for _, p := range s.Peers {
			if p.Role == "host" {
				hosts++
			}
		}
		if hosts > 1 {
			return fmt.Errorf("%w: a guest can follow only one host", errSession)
		}
	}
	if len(s.RelayTicket) > maxTicketLen || (s.RelayTicket != "" && !strings.HasPrefix(s.RelayTicket, ticketPrefix)) {
		return fmt.Errorf("%w: bad relayTicket", errSession)
	}
	if s.PortMap != "" {
		if _, err := parsePortMaps(s.PortMap); err != nil {
			return fmt.Errorf("%w: portMap: %v", errSession, err)
		}
	}
	return nil
}

// candidateEndpoints turns a peer's announced endpoints into the rotation list.
func (e *Engine) candidateEndpoints(p PeerSpec, key Key) []string {
	var eps []string
	if !e.cfg.ForceRelay {
		for _, s := range p.Endpoints {
			ap, err := netip.ParseAddrPort(s)
			if err != nil || !ap.Addr().Is4() || ap.Port() == 0 || Overlay.Contains(ap.Addr()) ||
				ap.Addr().IsUnspecified() || ap.Addr().IsMulticast() || (ap.Addr().IsLoopback() && !e.cfg.AllowLoopback) {
				continue
			}
			if !slices.Contains(eps, ap.String()) {
				eps = append(eps, ap.String())
			}
			if len(eps) == 8 {
				break
			}
		}
	}
	if e.cfg.Relay.IsValid() {
		eps = append(eps, relayEndpoint_+RelayIDOf(key).String()) // last resort, always works
	}
	return eps
}

const maxSessions = 4

type fwdState struct {
	key   string
	fs    []*forwarder
	err   string
	maps  []PortMap // guest: local=remote ports actually mirrored
	stats MirrorStats
	// Host: overlay addresses of this world's members. Swapped on every session change, so a
	// friend removed from the world is cut off at once without restarting the share.
	members atomic.Pointer[map[netip.Addr]bool]
}

// allows reports whether a packet from addr may reach this world.
func (f *fwdState) allows(addr netip.Addr) bool {
	m := f.members.Load()
	return m != nil && (*m)[addr]
}

// SetSession adds or updates the session of one world. Other worlds' sessions stay.
// Peers that stay keep their links.
func (e *Engine) SetSession(s SessionSpec) error {
	if err := validateSession(&s); err != nil {
		return err
	}
	for _, p := range s.Peers {
		if _, err := ParseKey(p.PublicKey); err != nil {
			return fmt.Errorf("%w: peer %q has a bad public key", errSession, p.DeviceID)
		}
	}
	e.mu.Lock()
	defer e.mu.Unlock()
	if _, ok := e.sessions[s.WorldID]; !ok && len(e.sessions) >= maxSessions {
		return fmt.Errorf("%w: at most %d worlds at once", errSession, maxSessions)
	}
	if _, ok := e.sessions[s.WorldID]; !ok {
		e.order = append(e.order, s.WorldID) // first set first; updates keep the place
	}
	e.sessions[s.WorldID] = &s
	return e.reconcileLocked()
}

// ClearSession leaves one world, or every world when worldID is empty.
func (e *Engine) ClearSession(worldID string) {
	e.mu.Lock()
	defer e.mu.Unlock()
	for sha, o := range e.offers { // leaving a world withdraws its files and stops its downloads
		if worldID == "" || o.world == worldID {
			delete(e.offers, sha)
		}
	}
	for _, j := range e.fetches {
		if worldID == "" || j.world == worldID {
			j.cancel()
		}
	}
	if worldID == "" {
		e.sessions = map[string]*SessionSpec{}
		e.order = nil
	} else {
		delete(e.sessions, worldID)
		e.order = slices.DeleteFunc(e.order, func(w string) bool { return w == worldID })
	}
	_ = e.reconcileLocked()
}

// reconcileLocked makes WireGuard peers and game forwarders match all sessions.
func (e *Engine) reconcileLocked() error {
	type want struct {
		spec    PeerSpec
		worlds  []string
		eps     []string
		mayHost map[string]*bool
		strict  map[string]bool
	}
	wanted := map[Key]*want{}
	for _, w := range e.order {
		for _, p := range e.sessions[w].Peers {
			k, _ := ParseKey(p.PublicKey)
			if k == e.pub {
				continue
			}
			if len(p.DisplayName) > 40 {
				p.DisplayName = p.DisplayName[:40]
			}
			cur := wanted[k]
			if cur == nil {
				cur = &want{spec: p, mayHost: map[string]*bool{}, strict: map[string]bool{}}
				wanted[k] = cur
			}
			cur.worlds = append(cur.worlds, w)
			cur.mayHost[w] = p.MayHost
			cur.strict[w] = e.sessions[w].StrictHosts
			for _, ep := range p.Endpoints {
				if !slices.Contains(cur.eps, ep) {
					cur.eps = append(cur.eps, ep)
				}
			}
		}
	}
	if len(wanted) > maxPeers {
		return fmt.Errorf("%w: at most %d friends in total", errSession, maxPeers)
	}
	// Network addresses come from a 16-bit hash of the key, so two keys can share one. The tunnel routes an
	// address to one peer only, and saves are served by address: on a collision every peer that may not
	// host a world (or that collides with this PC) is left out, so it can never pose as one that may.
	byAddr := map[netip.Addr][]Key{}
	for k := range wanted {
		byAddr[OverlayAddress(k)] = append(byAddr[OverlayAddress(k)], k)
	}
	for addr, keys := range byAddr {
		if len(keys) < 2 && addr != e.self {
			continue
		}
		for _, k := range keys {
			w := wanted[k]
			if addr == e.self || !mayHostAll(w.worlds, w.mayHost, w.strict) {
				delete(wanted, k)
				e.cfg.Logf("%s left out: its network address collides with another member", peerLabel(k))
			}
		}
	}
	var cfg strings.Builder
	for k := range e.members {
		if _, ok := wanted[k]; !ok {
			fmt.Fprintf(&cfg, "public_key=%s\nremove=true\n", k.Hex())
			delete(e.members, k)
		}
	}
	for k, w := range wanted {
		spec := w.spec
		spec.Endpoints = w.eps
		eps := e.candidateEndpoints(spec, k)
		m := e.members[k]
		if m == nil {
			m = &member{key: k, addr: OverlayAddress(k)}
			e.members[k] = m
			fmt.Fprintf(&cfg, "public_key=%s\npersistent_keepalive_interval=20\nreplace_allowed_ips=true\nallowed_ip=%s/32\n", k.Hex(), m.addr)
			if len(eps) > 0 {
				fmt.Fprintf(&cfg, "endpoint=%s\n", eps[0])
				m.tried = time.Now()
			}
		} else if !slices.Equal(m.endpoints, eps) {
			// Keep a working link; a searching one restarts with the fresh list.
			if !m.connected && len(eps) > 0 {
				fmt.Fprintf(&cfg, "public_key=%s\nupdate_only=true\nendpoint=%s\n", k.Hex(), eps[0])
				m.next, m.tried = 0, time.Now()
			}
		}
		m.spec, m.endpoints, m.worlds, m.mayHost, m.strict = spec, eps, w.worlds, w.mayHost, w.strict
		if m.next >= len(eps) {
			m.next = 0
		}
	}
	if cfg.Len() > 0 {
		if err := e.dev.IpcSet(cfg.String()); err != nil {
			return fmt.Errorf("tunnel configuration: %w", err)
		}
	}
	var tickets []string
	for _, w := range e.order {
		if t := e.sessions[w].RelayTicket; t != "" && !slices.Contains(tickets, t) {
			tickets = append(tickets, t)
		}
	}
	e.bind.SetTickets(tickets)
	e.applyForwardersLocked()
	return nil
}

// forwardPlan says what one session needs: a share (host) or a mirror of its host (guest).
func (e *Engine) forwardPlan(s *SessionSpec) (string, []PortMap, func(*fwdState) ([]*forwarder, error)) {
	tag := e.cfg.Tag
	if s.Tag != nil {
		tag = *s.Tag
	}
	switch s.Role {
	case "host":
		ports := slices.Clone(s.Ports)
		return fmt.Sprintf("host|%v", ports), nil, func(f *fwdState) ([]*forwarder, error) {
			return startHostShare(e.tnet, e.self, ports, &f.stats, f.allows)
		}
	case "guest":
		for _, p := range s.Peers {
			if p.Role != "host" {
				continue
			}
			k, err := ParseKey(p.PublicKey)
			if err != nil || k == e.pub {
				continue
			}
			var maps []PortMap
			if s.PortMap != "" {
				m, err := parsePortMaps(s.PortMap)
				if err != nil {
					return "", nil, nil
				}
				maps = m
			} else {
				remote, err := parsePorts(joinPorts(p.Ports))
				if err != nil {
					return "", nil, nil
				}
				maps = autoPortMap(remote, e.avoidPortsLocked(s.WorldID))
			}
			addr := OverlayAddress(k)
			return fmt.Sprintf("guest|%s|%v|%q", addr, maps, tag), maps, func(f *fwdState) ([]*forwarder, error) {
				return startMirror(e.tnet, addr, maps, tag, &f.stats)
			}
		}
	}
	return "", nil, nil
}

// applyForwardersLocked (re)starts shares and mirrors whose inputs changed.
func (e *Engine) applyForwardersLocked() {
	for w, f := range e.fwds {
		if _, ok := e.sessions[w]; !ok {
			closeAll(f.fs)
			delete(e.fwds, w)
		}
	}
	for _, w := range e.order {
		key, maps, start := e.forwardPlan(e.sessions[w])
		f := e.fwds[w]
		if f == nil {
			f = &fwdState{}
			e.fwds[w] = f
		}
		f.members.Store(e.worldMembersLocked(e.sessions[w]))
		if key == f.key && f.err == "" && (key == "" || len(f.fs) > 0) {
			continue
		}
		closeAll(f.fs)
		f.fs, f.key, f.err, f.maps = nil, key, "", maps
		if key == "" {
			continue
		}
		fs, err := start(f)
		if err != nil {
			f.err = err.Error()
			continue
		}
		f.fs = fs
	}
}

// peerLabel names a friend in the log without their name or address: logs are shared in
// support bundles, so they carry only a short, stable fragment of the device key.
func peerLabel(k Key) string {
	return "friend " + k.Hex()[:8]
}

// pathKind says how a friend is reached, without their address.
func pathKind(endpoint string) string {
	if strings.HasPrefix(endpoint, relayEndpoint_) {
		return "the Sharever Relay"
	}
	return "a direct link"
}

// worldMembersLocked lists the overlay addresses of the members of one world (never this PC).
func (e *Engine) worldMembersLocked(s *SessionSpec) *map[netip.Addr]bool {
	m := map[netip.Addr]bool{}
	for _, p := range s.Peers {
		if k, err := ParseKey(p.PublicKey); err == nil && k != e.pub {
			m[OverlayAddress(k)] = true
		}
	}
	return &m
}

func joinPorts(ps []uint16) string {
	if len(ps) == 0 {
		return defaultGamePort
	}
	var b strings.Builder
	for i, p := range ps {
		if i > 0 {
			b.WriteByte(',')
		}
		fmt.Fprint(&b, p)
	}
	return b.String()
}

func (e *Engine) loop() {
	defer e.wg.Done()
	tick := time.NewTicker(time.Second)
	defer tick.Stop()
	lastStun, lastLocal := time.Now(), time.Now()
	for {
		select {
		case <-e.stop:
			return
		case <-tick.C:
		}
		if time.Since(lastStun) >= stunEvery {
			lastStun = time.Now()
			e.bind.ProbePublic()
		}
		if time.Since(lastLocal) >= localEPsEvery {
			lastLocal = time.Now()
			eps := localEndpoints(e.cfg.Port)
			e.mu.Lock()
			e.localEPs = eps
			e.mu.Unlock()
		}
		stats := readPeerStats(e.dev)
		e.mu.Lock()
		retryForwarders := false
		for _, f := range e.fwds {
			if f.err != "" {
				retryForwarders = true // e.g. the game had not freed a port yet
			}
		}
		for _, m := range e.members {
			s := stats[m.key.Hex()]
			m.stats = s
			fresh := !s.handshake.IsZero() && time.Since(s.handshake) < handshakeFresh
			if fresh && !m.connected {
				m.since = time.Now()
				m.everUp = true
				e.cfg.Logf("Connected to %s via %s", peerLabel(m.key), pathKind(s.endpoint))
			} else if !fresh && m.connected {
				e.cfg.Logf("Lost %s, searching again", peerLabel(m.key))
			}
			m.connected = fresh
			if !fresh && len(m.endpoints) > 1 && time.Since(m.tried) > rotateEvery {
				m.next = (m.next + 1) % len(m.endpoints)
				_ = e.dev.IpcSet(fmt.Sprintf("public_key=%s\nupdate_only=true\nendpoint=%s\n", m.key.Hex(), m.endpoints[m.next]))
				m.tried = time.Now()
			}
			e.checkDirectLocked(m, s)
			if fresh && time.Since(m.lastPing) >= pingEvery {
				m.lastPing = time.Now()
				go e.ping(m)
			}
		}
		if retryForwarders {
			e.applyForwardersLocked()
		}
		e.probeDirectLocked()
		e.mu.Unlock()
	}
}

// ping measures round-trip time to a member through the tunnel (ICMP echo inside the overlay).
func (e *Engine) ping(m *member) {
	m.pingMu.Lock()
	if m.pinging {
		m.pingMu.Unlock()
		return
	}
	m.pinging = true
	m.pingMu.Unlock()
	rtt := pingOnce(e.tnet, m.addr, 2*time.Second)
	m.pingMu.Lock()
	m.pinging = false
	m.rtts = append(m.rtts, rtt)
	if len(m.rtts) > pingWindow {
		m.rtts = m.rtts[len(m.rtts)-pingWindow:]
	}
	m.pingMu.Unlock()
}

func pingOnce(tnet *netstack.Net, addr netip.Addr, timeout time.Duration) time.Duration {
	ctx, cancel := context.WithTimeout(context.Background(), timeout)
	defer cancel()
	c, err := tnet.DialContext(ctx, "ping4", addr.String())
	if err != nil {
		return 0
	}
	defer c.Close()
	var id [4]byte
	_, _ = rand.Read(id[:])
	req := make([]byte, 8+16)
	req[0] = 8 // echo request
	copy(req[4:8], id[:])
	copy(req[8:], "sharever-network")
	binary.BigEndian.PutUint16(req[2:4], fold(sum(req, 0)))
	_ = c.SetDeadline(time.Now().Add(timeout))
	start := time.Now()
	if _, err := c.Write(req); err != nil {
		return 0
	}
	buf := make([]byte, 1500)
	for {
		n, err := c.Read(buf)
		if err != nil {
			return 0
		}
		if n >= 8 && buf[0] == 0 && string(buf[8:n]) == "sharever-network" {
			if d := time.Since(start); d > 0 {
				return d
			}
			return time.Microsecond
		}
	}
}

// ---------------------------------------------------------------- status

type LinkQuality struct {
	PingMs   int      `json:"pingMs,omitempty"`   // median of recent samples
	JitterMs int      `json:"jitterMs,omitempty"` // spread of recent samples
	LossPct  int      `json:"lossPct"`
	Samples  int      `json:"samples"`
	Rating   string   `json:"rating"`             // "good" | "ok" | "poor" | "unknown"
	Warnings []string `json:"warnings,omitempty"` // machine codes, see README
}

func (m *member) quality(path string) LinkQuality {
	m.pingMu.Lock()
	rtts := slices.Clone(m.rtts)
	m.pingMu.Unlock()
	q := LinkQuality{Samples: len(rtts), Rating: "unknown"}
	var ok []time.Duration
	for _, r := range rtts {
		if r > 0 {
			ok = append(ok, r)
		}
	}
	if len(rtts) > 0 {
		q.LossPct = (len(rtts) - len(ok)) * 100 / len(rtts)
	}
	if len(ok) > 0 {
		sort.Slice(ok, func(i, j int) bool { return ok[i] < ok[j] })
		q.PingMs = int(ok[len(ok)/2].Milliseconds())
		if q.PingMs == 0 {
			q.PingMs = 1
		}
		q.JitterMs = int((ok[len(ok)-1] - ok[0]).Milliseconds())
	}
	if path == "relay" {
		q.Warnings = append(q.Warnings, "relay")
	}
	switch {
	case q.PingMs >= 250:
		q.Warnings = append(q.Warnings, "very_high_ping")
	case q.PingMs >= 150:
		q.Warnings = append(q.Warnings, "high_ping")
	}
	if len(rtts) >= 4 && q.LossPct >= 15 {
		q.Warnings = append(q.Warnings, "packet_loss")
	}
	if len(ok) >= 4 && q.JitterMs >= 80 {
		q.Warnings = append(q.Warnings, "unstable")
	}
	if len(ok) > 0 {
		switch {
		case q.PingMs < 150 && q.LossPct < 5 && q.JitterMs < 80:
			q.Rating = "good"
		case q.PingMs < 250 && q.LossPct < 15:
			q.Rating = "ok"
		default:
			q.Rating = "poor"
		}
	} else if len(rtts) >= 3 {
		q.Rating = "poor"
	}
	return q
}

type SessionStatus struct {
	WorldID      string `json:"worldId"`
	Role         string `json:"role"`
	GameTraffic  string `json:"gameTraffic"` // "on" | "waiting_for_host" | "error"
	Error        string `json:"error,omitempty"`
	ActivePlayer int    `json:"activeGameSessions"`
	Packets      uint64 `json:"gamePackets"`
	// Guest: "local=remote" ports actually mirrored on this PC (local differs when moved aside).
	LocalPorts string `json:"localPorts,omitempty"`
}

func (e *Engine) Status() Status {
	id := e.Identity()
	st := Status{Version: version, API: apiLevel, Mode: "mirror", Adapter: adapterName, Name: e.name,
		Address: e.self.String(), Network: Overlay.String(), Members: []MemberStatus{}, Sessions: []SessionStatus{},
		PublicKey: id.PublicKey, Endpoints: id.Endpoints, RelayRegistered: id.RelayUp, RelayRejected: id.RelayNo,
		UptimeSec: int64(time.Since(e.started).Seconds())}
	e.mu.Lock()
	defer e.mu.Unlock()
	for _, w := range e.order {
		s := e.sessions[w]
		f := e.fwds[w]
		ss := SessionStatus{WorldID: s.WorldID, Role: s.Role, GameTraffic: "on"}
		if f != nil {
			ss.Error = f.err
			if len(f.maps) > 0 && f.err == "" {
				parts := make([]string, len(f.maps))
				for i, m := range f.maps {
					parts[i] = fmt.Sprintf("%d=%d", m.Local, m.Remote)
				}
				ss.LocalPorts = strings.Join(parts, ",")
			}
			f.stats.mu.Lock()
			ss.ActivePlayer, ss.Packets = f.stats.Sessions, f.stats.Packets
			f.stats.mu.Unlock()
		}
		switch {
		case ss.Error != "":
			ss.GameTraffic = "error"
		case f == nil || len(f.fs) == 0:
			ss.GameTraffic = "waiting_for_host"
		}
		st.Sessions = append(st.Sessions, ss)
	}
	if n := len(st.Sessions); n > 0 {
		last := st.Sessions[n-1]
		st.Session = &last // compatibility: the newest session
	}
	for _, m := range e.members {
		ms := MemberStatus{Name: m.spec.DisplayName, DeviceID: m.spec.DeviceID, Role: m.spec.Role, Worlds: m.worlds,
			Address: m.addr.String(), State: "searching", BytesSent: m.stats.tx, BytesReceived: m.stats.rx}
		if m.everUp && !m.connected {
			ms.State = "reconnecting"
		}
		if m.connected {
			ms.State, ms.Endpoint, ms.Path = "connected", m.stats.endpoint, "direct"
			if strings.HasPrefix(m.stats.endpoint, relayEndpoint_) {
				ms.Path = "relay"
			}
			ms.LastHandshake = m.stats.handshake.UTC().Format(time.RFC3339)
			ms.ConnectedSec = int64(time.Since(m.since).Seconds())
			q := m.quality(ms.Path)
			ms.Quality = &q
		}
		st.Members = append(st.Members, ms)
	}
	sort.Slice(st.Members, func(i, j int) bool { return st.Members[i].Address < st.Members[j].Address })
	st.Transfers = e.transferStatus()
	st.Requests = e.requestStatus()
	sort.Slice(st.Transfers, func(i, j int) bool {
		return st.Transfers[i].SHA256+st.Transfers[i].Direction < st.Transfers[j].SHA256+st.Transfers[j].Direction
	})
	return st
}

var _ net.Addr = (*net.UDPAddr)(nil)

// avoidPortsLocked: ports a guest mirror of world must not bind locally: the reserved
// game ports plus every port this PC shares as host, and every port another mirror holds.
func (e *Engine) avoidPortsLocked(world string) map[uint16]bool {
	avoid := map[uint16]bool{}
	for _, p := range e.cfg.Reserved {
		avoid[p] = true
	}
	for _, w := range e.order {
		o := e.sessions[w]
		if o.Role == "host" {
			for _, p := range o.Ports {
				avoid[p] = true
			}
		} else if w != world && o.PortMap != "" {
			if ms, err := parsePortMaps(o.PortMap); err == nil {
				for _, m := range ms {
					avoid[m.Local] = true
				}
			}
		}
	}
	// Mirrors of worlds added earlier keep their ports; later ones move around them.
	for _, w := range e.order {
		if w == world {
			break
		}
		if f := e.fwds[w]; f != nil {
			for _, m := range f.maps {
				avoid[m.Local] = true
			}
		}
	}
	return avoid
}

// autoPortMap mirrors remote ports 1:1 unless a port is in avoid. A moved Steam query port
// stays in 27015-27020 (the range the ARK LAN list scans); other ports move up by 10000.
func autoPortMap(remote []uint16, avoid map[uint16]bool) []PortMap {
	used := map[uint16]bool{}
	free := func(p uint16) bool { return p != 0 && !avoid[p] && !used[p] }
	out := make([]PortMap, 0, len(remote))
	for _, r := range remote {
		l := r
		if !free(l) {
			l = 0
			if r >= 27015 && r <= 27020 {
				for c := uint16(27015); c <= 27020; c++ {
					if free(c) {
						l = c
						break
					}
				}
			}
			for c := uint32(r) + 10000; l == 0 && c <= 65535; c += 10000 {
				if free(uint16(c)) {
					l = uint16(c)
				}
			}
			if l == 0 {
				for c := uint16(40000); c < 65535; c++ {
					if free(c) {
						l = c
						break
					}
				}
			}
		}
		used[l] = true
		out = append(out, PortMap{Local: l, Remote: r})
	}
	return out
}

// newInnerBind makes the engine's UDP socket: on every interface in netd, on loopback in tests (no
// firewall prompt for the test binary).
var newInnerBind = func() conn.Bind { return &hearingBind{conn.NewDefaultBind()} }
