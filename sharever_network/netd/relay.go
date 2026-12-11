package main

// Sharever Relay: the fallback path when two routers cannot be punched through
// (mobile carrier NAT, strict corporate or dormitory networks).
//
// The relay only moves already-encrypted WireGuard packets between registered
// members; it cannot read or change game traffic. It also answers STUN so
// members learn their internet address without third-party servers.
//
// Wire format (UDP):
//   member -> relay   "SHR1" | type | peer id (8) | payload
//   relay  -> member  "SHR1" | type | peer id (8) | payload   (peer id = sender)
//   type 1 = data, type 2 = hello (payload = 32-byte public key, then optional "\n"-separated
//   relay tickets, see ticket.go), type 3 = hello ack, type 4 = hello refused (ticket needed)
// A member id is the first 8 bytes of SHA-256(public key).

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"flag"
	"fmt"
	"net"
	"net/netip"
	"os"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"golang.zx2c4.com/wireguard/conn"
)

var relayMagic = []byte("SHR1")

const (
	relayHeader     = 13
	relayData       = 1
	relayHello      = 2
	relayHelloAck   = 3
	relayHelloNack  = 4 // the relay requires a valid ticket
	relayIDLen      = 8
	relayEndpoint_  = "relay:"
	helloInterval   = 20 * time.Second
	registrationTTL = 75 * time.Second
)

type RelayID [relayIDLen]byte

func RelayIDOf(pub Key) RelayID {
	h := sha256.Sum256(pub[:])
	return RelayID(h[:relayIDLen])
}

func (id RelayID) String() string { return hex.EncodeToString(id[:]) }

func relayPacket(typ byte, id RelayID, payload []byte) []byte {
	b := make([]byte, relayHeader+len(payload))
	copy(b, relayMagic)
	b[4] = typ
	copy(b[5:13], id[:])
	copy(b[13:], payload)
	return b
}

func parseRelayPacket(b []byte) (typ byte, id RelayID, payload []byte, ok bool) {
	if len(b) < relayHeader || !bytes.Equal(b[:4], relayMagic) {
		return 0, id, nil, false
	}
	copy(id[:], b[5:13])
	return b[4], id, b[13:], true
}

// ---------------------------------------------------------------- client side

// relayedEndpoint is a WireGuard endpoint that reaches a member through the relay.
type relayedEndpoint struct {
	id    RelayID
	relay netip.AddrPort
}

func (e *relayedEndpoint) ClearSrc()           {}
func (e *relayedEndpoint) SrcToString() string { return "" }
func (e *relayedEndpoint) DstToString() string { return relayEndpoint_ + e.id.String() }
func (e *relayedEndpoint) DstToBytes() []byte {
	b, _ := e.relay.MarshalBinary()
	return append(b, e.id[:]...)
}
func (e *relayedEndpoint) DstIP() netip.Addr { return e.relay.Addr() }
func (e *relayedEndpoint) SrcIP() netip.Addr { return netip.Addr{} }

// RelayBind wraps the normal UDP bind. Direct packets pass through untouched;
// packets for a relayed endpoint get the relay header and go to the relay.
type RelayBind struct {
	conn.Bind
	relay    netip.AddrPort
	self     RelayID
	selfKey  Key
	relayEP  atomic.Pointer[conn.Endpoint]
	lastAck  atomic.Int64
	lastNack atomic.Int64
	tickets  atomic.Pointer[[]string]
	helloNow chan struct{}
	stop     chan struct{}
	stopOnce sync.Once

	// Live STUN through the tunnel socket: the relay also answers STUN, so the
	// public address WireGuard really uses is known and refreshed after network changes.
	stunMu     sync.Mutex
	stunTx     [12]byte
	public     atomic.Pointer[netip.AddrPort]
	publicSeen atomic.Int64

	// Direct-path probes (probe.go).
	allowProbe atomic.Pointer[func(Key) bool]
	pongs      chan probeEvent
	prefMu     sync.RWMutex
	prefByID   map[RelayID]*directPref
	prefByAddr map[string]*directPref
}

// ProbePublic asks the relay (over the tunnel socket) for our public address.
// The answer arrives asynchronously; read it with Public.
func (b *RelayBind) ProbePublic() {
	ep := b.relayEP.Load()
	if ep == nil {
		return
	}
	req, tx := stunRequest()
	b.stunMu.Lock()
	b.stunTx = tx
	b.stunMu.Unlock()
	_ = b.Bind.Send([][]byte{req}, *ep)
}

// Public returns the last public address the relay reported and when it was learned.
func (b *RelayBind) Public() (netip.AddrPort, time.Time) {
	p := b.public.Load()
	if p == nil {
		return netip.AddrPort{}, time.Time{}
	}
	return *p, time.Unix(0, b.publicSeen.Load())
}

func NewRelayBind(inner conn.Bind, relay netip.AddrPort, self Key) *RelayBind {
	return &RelayBind{Bind: inner, relay: relay, self: RelayIDOf(self), selfKey: self, helloNow: make(chan struct{}, 1),
		pongs: make(chan probeEvent, 16), prefByID: map[RelayID]*directPref{}, prefByAddr: map[string]*directPref{}}
}

// SetTickets updates the relay tickets sent with every hello; a change is sent at once.
func (b *RelayBind) SetTickets(t []string) {
	if len(t) > maxTickets {
		t = t[:maxTickets]
	}
	if old := b.tickets.Load(); old != nil && slices.Equal(*old, t) {
		return
	}
	c := slices.Clone(t)
	b.tickets.Store(&c)
	select {
	case b.helloNow <- struct{}{}:
	default:
	}
}

// Rejected reports whether the relay recently refused us for lack of a valid ticket.
func (b *RelayBind) Rejected() bool {
	n := b.lastNack.Load()
	return n != 0 && n > b.lastAck.Load() && time.Since(time.Unix(0, n)) < registrationTTL
}

// Registered reports whether the relay acknowledged us recently.
func (b *RelayBind) Registered() bool {
	t := b.lastAck.Load()
	return t != 0 && time.Since(time.Unix(0, t)) < registrationTTL
}

func (b *RelayBind) Open(port uint16) ([]conn.ReceiveFunc, uint16, error) {
	fns, actual, err := b.Bind.Open(port)
	if err != nil || !b.relay.IsValid() {
		return fns, actual, err
	}
	ep, err := b.Bind.ParseEndpoint(b.relay.String())
	if err != nil {
		return fns, actual, err
	}
	b.relayEP.Store(&ep)
	wrapped := make([]conn.ReceiveFunc, len(fns))
	for i, fn := range fns {
		wrapped[i] = b.wrapReceive(fn)
	}
	b.stop = make(chan struct{})
	b.stopOnce = sync.Once{}
	go b.helloLoop(b.stop)
	return wrapped, actual, nil
}

func (b *RelayBind) Close() error {
	if b.stop != nil {
		b.stopOnce.Do(func() { close(b.stop) })
	}
	return b.Bind.Close()
}

func (b *RelayBind) helloPacket() []byte {
	payload := slices.Clone(b.selfKey[:])
	if t := b.tickets.Load(); t != nil && len(*t) > 0 {
		payload = append(payload, '\n')
		payload = append(payload, strings.Join(*t, "\n")...)
	}
	return relayPacket(relayHello, b.self, payload)
}

func (b *RelayBind) helloLoop(stop chan struct{}) {
	t := time.NewTicker(helloInterval)
	defer t.Stop()
	for {
		if ep := b.relayEP.Load(); ep != nil {
			_ = b.Bind.Send([][]byte{b.helloPacket()}, *ep)
		}
		select {
		case <-stop:
			return
		case <-t.C:
		case <-b.helloNow:
		}
	}
}

func (b *RelayBind) wrapReceive(fn conn.ReceiveFunc) conn.ReceiveFunc {
	return func(packets [][]byte, sizes []int, eps []conn.Endpoint) (int, error) {
		n, err := fn(packets, sizes, eps)
		for i := 0; i < n; i++ {
			if eps[i] == nil {
				continue
			}
			if eps[i].DstToString() != b.relay.String() {
				if sizes[i] == probeLen && b.handleProbe(packets[i][:sizes[i]], eps[i]) {
					sizes[i] = 0
				} else {
					b.sawDirect(eps[i].DstToString())
				}
				continue
			}
			typ, id, payload, ok := parseRelayPacket(packets[i][:sizes[i]])
			if !ok {
				b.stunMu.Lock()
				tx := b.stunTx
				b.stunMu.Unlock()
				if ap, err := parseStunResponse(packets[i][:sizes[i]], tx); err == nil {
					ap = netip.AddrPortFrom(ap.Addr().Unmap(), ap.Port())
					b.public.Store(&ap)
					b.publicSeen.Store(time.Now().UnixNano())
				}
				sizes[i] = 0
				continue
			}
			switch typ {
			case relayData:
				sizes[i] = copy(packets[i], payload)
				if ep := b.directFor(id); ep != nil {
					eps[i] = ep // late relayed packet: don't let WireGuard roam back off a working direct path
				} else {
					eps[i] = &relayedEndpoint{id: id, relay: b.relay}
				}
			case relayHelloAck:
				b.lastAck.Store(time.Now().UnixNano())
				sizes[i] = 0
			case relayHelloNack:
				b.lastNack.Store(time.Now().UnixNano())
				sizes[i] = 0
			default:
				sizes[i] = 0
			}
		}
		return n, err
	}
}

func (b *RelayBind) Send(bufs [][]byte, ep conn.Endpoint) error {
	re, ok := ep.(*relayedEndpoint)
	if !ok {
		return b.Bind.Send(bufs, ep)
	}
	relay := b.relayEP.Load()
	if relay == nil {
		return errors.New("relay not configured")
	}
	out := make([][]byte, len(bufs))
	for i, p := range bufs {
		out[i] = relayPacket(relayData, re.id, p)
	}
	return b.Bind.Send(out, *relay)
}

func (b *RelayBind) ParseEndpoint(s string) (conn.Endpoint, error) {
	if rest, ok := strings.CutPrefix(s, relayEndpoint_); ok {
		raw, err := hex.DecodeString(rest)
		if err != nil || len(raw) != relayIDLen || !b.relay.IsValid() {
			return nil, errors.New("invalid relay endpoint")
		}
		return &relayedEndpoint{id: RelayID(raw), relay: b.relay}, nil
	}
	return b.Bind.ParseEndpoint(s)
}

// ---------------------------------------------------------------- server side

type relayMember struct {
	worlds   map[string]time.Time // world -> ticket expiry (auth mode only)
	addr     netip.AddrPort
	seen     time.Time
	tokens   float64 // byte budget for rate limiting
	refilled time.Time
}

type relayServer struct {
	mu                 sync.Mutex
	members            map[RelayID]*relayMember
	authKey            []byte  // nil = open relay (no tickets needed)
	byteRate           float64 // bytes per second per member
	burst              float64
	forwarded, dropped atomic.Uint64
	rejected           atomic.Uint64
}

// shareWorld: in auth mode the relay only connects members with valid tickets for a common world.
func shareWorld(a, b *relayMember, now time.Time) bool {
	for w, exp := range a.worlds {
		if now.Before(exp) {
			if e2, ok := b.worlds[w]; ok && now.Before(e2) {
				return true
			}
		}
	}
	return false
}

// relayAuthMode refuses an open relay unless asked for by name: a production relay without its key would
// forward anybody's traffic (security program v2.0, P0-2).
func relayAuthMode(keyFile string, insecureOpen bool) error {
	switch {
	case keyFile != "" && insecureOpen:
		return errors.New("--auth-key-file and --insecure-open exclude each other")
	case keyFile == "" && !insecureOpen:
		return errors.New("--auth-key-file is required (use --insecure-open only for local development)")
	}
	return nil
}

func cmdRelay(args []string) int {
	fs := flag.NewFlagSet("relay", flag.ExitOnError)
	listen := fs.String("listen", ":3478", "UDP address to serve relay and STUN on")
	rate := fs.Float64("rate-mbit", 20, "per-member forwarding limit in Mbit/s")
	keyFile := fs.String("auth-key-file", "", "shared sharever.app key (hex): only members with a valid ticket may use the relay (required)")
	insecure := fs.Bool("insecure-open", false, "development only: run without tickets, so anyone may use the relay")
	_ = fs.Parse(args)
	if err := relayAuthMode(*keyFile, *insecure); err != nil {
		fmt.Fprintln(os.Stderr, "Error:", err)
		return 2
	}
	var authKey []byte
	if *keyFile != "" {
		k, err := loadRelayKey(*keyFile)
		if err != nil {
			fmt.Fprintln(os.Stderr, "Error:", err)
			return 1
		}
		authKey = k
	}
	addr, err := net.ResolveUDPAddr("udp4", *listen)
	if err != nil {
		fmt.Fprintln(os.Stderr, "Error:", err)
		return 1
	}
	sock, err := net.ListenUDP("udp4", addr)
	if err != nil {
		fmt.Fprintln(os.Stderr, "Error:", err)
		return 1
	}
	s := &relayServer{members: map[RelayID]*relayMember{}, byteRate: *rate * 125000, burst: *rate * 125000, authKey: authKey}
	mode := "open: any member may use it"
	if authKey != nil {
		mode = "tickets required"
	}
	fmt.Printf("Sharever Relay %s listening on %s (relay + STUN, %s)\n", version, sock.LocalAddr(), mode)
	go func() {
		for range time.Tick(time.Minute) {
			n := s.expire()
			fmt.Printf("[%s] %d members, %d packets forwarded, %d dropped, %d hellos refused\n",
				time.Now().Format("15:04:05"), n, s.forwarded.Load(), s.dropped.Load(), s.rejected.Load())
		}
	}()
	buf := make([]byte, 65535)
	for {
		n, from, err := sock.ReadFromUDPAddrPort(buf)
		if err != nil {
			continue
		}
		s.handle(sock, buf[:n], netip.AddrPortFrom(from.Addr().Unmap(), from.Port()))
	}
}

func (s *relayServer) expire() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	for id, m := range s.members {
		if time.Since(m.seen) > registrationTTL {
			delete(s.members, id)
		}
	}
	return len(s.members)
}

func (s *relayServer) handle(sock *net.UDPConn, b []byte, from netip.AddrPort) {
	if resp := stunServe(b, from); resp != nil {
		_, _ = sock.WriteToUDPAddrPort(resp, from)
		return
	}
	typ, id, payload, ok := parseRelayPacket(b)
	if !ok {
		return
	}
	now := time.Now()
	switch typ {
	case relayHello:
		if len(payload) < 32 || RelayIDOf(Key(payload[:32])) != id {
			return
		}
		pub := Key(payload[:32])
		var worlds map[string]time.Time
		if s.authKey != nil {
			worlds = map[string]time.Time{}
			if len(payload) > 33 && payload[32] == '\n' {
				for i, t := range strings.Split(string(payload[33:]), "\n") {
					if i == maxTickets {
						break
					}
					if w, exp, err := verifyTicket(s.authKey, t, pub, now); err == nil {
						worlds[w] = exp
					}
				}
			}
			if len(worlds) == 0 {
				s.rejected.Add(1)
				_, _ = sock.WriteToUDPAddrPort(relayPacket(relayHelloNack, id, nil), from)
				return
			}
		}
		s.mu.Lock()
		m := s.members[id]
		if m == nil {
			m = &relayMember{tokens: s.burst, refilled: now}
			s.members[id] = m
		}
		m.addr, m.seen, m.worlds = from, now, worlds
		s.mu.Unlock()
		_, _ = sock.WriteToUDPAddrPort(relayPacket(relayHelloAck, id, nil), from)
	case relayData:
		s.mu.Lock()
		var src RelayID
		var sender *relayMember
		for mid, m := range s.members { // crews are small; a reverse index comes with sharever.app auth
			if m.addr == from {
				src, sender = mid, m
				break
			}
		}
		dst := s.members[id]
		allowed := false
		if sender != nil && dst != nil && (s.authKey == nil || shareWorld(sender, dst, now)) {
			sender.seen = now
			sender.tokens += now.Sub(sender.refilled).Seconds() * s.byteRate
			sender.refilled = now
			if sender.tokens > s.burst {
				sender.tokens = s.burst
			}
			if sender.tokens >= float64(len(payload)) {
				sender.tokens -= float64(len(payload))
				allowed = true
			}
		}
		var to netip.AddrPort
		if allowed {
			to = dst.addr
		}
		s.mu.Unlock()
		if !allowed {
			s.dropped.Add(1)
			return
		}
		_, _ = sock.WriteToUDPAddrPort(relayPacket(relayData, src, payload), to)
		s.forwarded.Add(1)
	}
}

// stunServe answers a STUN binding request with XOR-MAPPED-ADDRESS, or returns nil.
func stunServe(b []byte, from netip.AddrPort) []byte {
	if len(b) < 20 || binary.BigEndian.Uint16(b[0:2]) != 0x0001 || binary.BigEndian.Uint32(b[4:8]) != stunCookie || !from.Addr().Is4() {
		return nil
	}
	resp := make([]byte, 32)
	binary.BigEndian.PutUint16(resp[0:2], 0x0101)
	binary.BigEndian.PutUint16(resp[2:4], 12)
	copy(resp[4:20], b[4:20])
	a := resp[20:]
	binary.BigEndian.PutUint16(a[0:2], 0x0020)
	binary.BigEndian.PutUint16(a[2:4], 8)
	a[5] = 1
	binary.BigEndian.PutUint16(a[6:8], from.Port()^uint16(stunCookie>>16))
	ip := from.Addr().As4()
	binary.BigEndian.PutUint32(a[8:12], binary.BigEndian.Uint32(ip[:])^stunCookie)
	return resp
}

// cmdRelayCheck verifies that a Sharever Relay answers STUN and registration.
func cmdRelayCheck(args []string) int {
	if len(args) != 1 {
		fmt.Fprintln(os.Stderr, "Usage: sharever-netd relay-check host:3478")
		return 2
	}
	ua, err := net.ResolveUDPAddr("udp4", args[0])
	if err != nil {
		fmt.Fprintln(os.Stderr, "Error:", err)
		return 1
	}
	sock, err := net.ListenUDP("udp4", nil)
	if err != nil {
		fmt.Fprintln(os.Stderr, "Error:", err)
		return 1
	}
	defer sock.Close()
	ap, err := stunQuery(sock, []string{ua.String()})
	if err != nil {
		fmt.Println("Relay STUN: no answer -", err)
		return 1
	}
	fmt.Println("Relay STUN: OK, your internet address is", ap)
	priv, _ := NewPrivateKey()
	pub := priv.Public()
	start := time.Now()
	_, _ = sock.WriteToUDP(relayPacket(relayHello, RelayIDOf(pub), pub[:]), ua)
	_ = sock.SetReadDeadline(time.Now().Add(3 * time.Second))
	buf := make([]byte, 1500)
	for {
		n, _, err := sock.ReadFromUDP(buf)
		if err != nil {
			fmt.Println("Relay registration: no answer")
			return 1
		}
		if typ, _, _, ok := parseRelayPacket(buf[:n]); ok && typ == relayHelloAck {
			fmt.Printf("Relay registration: OK (%d ms round trip)\n", time.Since(start).Milliseconds())
			return 0
		}
	}
}
