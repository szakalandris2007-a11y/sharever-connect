package main

// Driverless mode ("mirror"): no virtual adapter, no administrator rights.
//
// WireGuard runs over an in-process TCP/IP stack (gVisor netstack). The
// overlay addresses exist only inside sharever-netd.
//
//   Host PC:   --share 7777,7778,27015
//              Packets that members send to the host's overlay address on these
//              ports are forwarded to the world on 127.0.0.1.
//   Friend PC: --mirror 10.77.x.y --ports 7777,7778,27015
//              sharever-netd listens on these UDP ports on the friend's own PC.
//              ARK's LAN search (a broadcast) reaches this mirror, which carries
//              it through the tunnel to the host. The world appears in the LAN
//              list at the friend's own address, and joining uses the same path.

import (
	"bytes"
	"encoding/binary"
	"errors"
	"fmt"
	"net"
	"net/netip"
	"strconv"
	"strings"
	"sync"
	"time"

	"golang.zx2c4.com/wireguard/tun/netstack"
)

const udpIdle = 3 * time.Minute

// PortMap pairs a port on this PC with the port on the host ("27016=27015"; a single number maps to itself).
type PortMap struct{ Local, Remote uint16 }

func parsePortMaps(s string) ([]PortMap, error) {
	var out []PortMap
	for _, f := range strings.Split(s, ",") {
		f = strings.TrimSpace(f)
		if f == "" {
			continue
		}
		l, r, pair := strings.Cut(f, "=")
		ports, err := parsePorts(l + "," + map[bool]string{true: r, false: l}[pair])
		if err != nil {
			return nil, err
		}
		out = append(out, PortMap{Local: ports[0], Remote: ports[1]})
	}
	if len(out) == 0 {
		return nil, errors.New("no ports given")
	}
	return out, nil
}

// tagA2SName marks the mirrored world in the LAN list ("The Island [Sharever] - (v361.7)").
// ARK puts its version at the end of the name, so the tag goes before it.
func tagA2SName(b []byte, tag string) []byte {
	if tag == "" || len(b) < 6 || string(b[:5]) != "\xff\xff\xff\xffI" {
		return b
	}
	end := bytes.IndexByte(b[6:], 0)
	if end < 0 {
		return b
	}
	name := b[6 : 6+end]
	at := bytes.LastIndex(name, []byte(" - (v"))
	if at < 0 {
		at = len(name)
	}
	out := make([]byte, 0, len(b)+len(tag))
	out = append(out, b[:6+at]...)
	out = append(out, tag...)
	return append(out, b[6+at:]...)
}

// rewriteA2SPort replaces the game port inside an A2S_INFO reply so the game
// connects to the mirror's port when it differs from the host's.
func rewriteA2SPort(b []byte, ports map[uint16]uint16) {
	if len(b) < 6 || string(b[:5]) != "\xff\xff\xff\xffI" {
		return
	}
	i := 6
	for k := 0; k < 4; k++ { // name, map, folder, game
		j := bytes.IndexByte(b[i:], 0)
		if j < 0 {
			return
		}
		i += j + 1
	}
	i += 2 + 7 // app id, players, max, bots, type, environment, visibility, VAC
	if i >= len(b) {
		return
	}
	j := bytes.IndexByte(b[i:], 0) // version
	if j < 0 {
		return
	}
	i += j + 1
	if i+3 > len(b) || b[i]&0x80 == 0 {
		return
	}
	port := binary.LittleEndian.Uint16(b[i+1 : i+3])
	if local, ok := ports[port]; ok {
		binary.LittleEndian.PutUint16(b[i+1:i+3], local)
	}
}

func parsePorts(s string) ([]uint16, error) {
	var out []uint16
	for _, f := range strings.Split(s, ",") {
		f = strings.TrimSpace(f)
		if f == "" {
			continue
		}
		p, err := strconv.ParseUint(f, 10, 16)
		if err != nil || p == 0 {
			return nil, fmt.Errorf("bad port %q", f)
		}
		out = append(out, uint16(p))
	}
	if len(out) == 0 {
		return nil, errors.New("no ports given")
	}
	return out, nil
}

// packetConn is the subset shared by net.UDPConn and gonet.UDPConn.
type packetConn interface {
	ReadFrom([]byte) (int, net.Addr, error)
	WriteTo([]byte, net.Addr) (int, error)
	Close() error
	SetReadDeadline(time.Time) error
}

type MirrorStats struct {
	mu       sync.Mutex
	Sessions int
	Packets  uint64
}

func (m *MirrorStats) add(sessions int, packets uint64) {
	m.mu.Lock()
	m.Sessions += sessions
	m.Packets += packets
	m.mu.Unlock()
}

// forwarder is one running UDP forward; Close stops it and every session it opened.
type forwarder struct {
	listen packetConn
	done   chan struct{}
	once   sync.Once
}

func (f *forwarder) Close() {
	f.once.Do(func() {
		close(f.done)
		f.listen.Close()
	})
}

// forwardUDP accepts datagrams on listen, and for every distinct sender opens an
// upstream "session" via dial. Replies on the session go back to that sender.
// It runs until the returned forwarder is closed.
func forwardUDP(listen packetConn, dial func() (packetConn, error), allow func(net.Addr) bool, stats *MirrorStats, onReply func([]byte) []byte) *forwarder {
	f := &forwarder{listen: listen, done: make(chan struct{})}
	go f.run(dial, allow, stats, onReply)
	return f
}

func (f *forwarder) run(dial func() (packetConn, error), allow func(net.Addr) bool, stats *MirrorStats, onReply func([]byte) []byte) {
	type session struct {
		up   packetConn
		last time.Time
	}
	var mu sync.Mutex
	sessions := map[string]*session{}
	defer func() {
		mu.Lock()
		for k, s := range sessions {
			s.up.Close()
			delete(sessions, k)
			stats.add(-1, 0)
		}
		mu.Unlock()
	}()
	go func() { // close idle sessions
		t := time.NewTicker(30 * time.Second)
		defer t.Stop()
		for {
			select {
			case <-f.done:
				return
			case <-t.C:
			}
			mu.Lock()
			for k, s := range sessions {
				if time.Since(s.last) > udpIdle {
					s.up.Close()
					delete(sessions, k)
					stats.add(-1, 0)
				}
			}
			mu.Unlock()
		}
	}()
	listen := f.listen
	buf := make([]byte, 65535)
	for {
		n, from, err := listen.ReadFrom(buf)
		if err != nil {
			select {
			case <-f.done:
				return
			default:
			}
			if errors.Is(err, net.ErrClosed) {
				return
			}
			// Windows reports ICMP "port unreachable" as a read error on UDP sockets; it is harmless.
			time.Sleep(time.Millisecond)
			continue
		}
		if allow != nil && !allow(from) {
			continue
		}
		key := from.String()
		mu.Lock()
		s := sessions[key]
		if s == nil {
			up, err := dial()
			if err != nil {
				mu.Unlock()
				continue
			}
			s = &session{up: up}
			sessions[key] = s
			stats.add(1, 0)
			go func(up packetConn, to net.Addr) {
				rb := make([]byte, 65535)
				for {
					m, _, err := up.ReadFrom(rb)
					if err != nil {
						return
					}
					out := rb[:m]
					if onReply != nil {
						out = onReply(out)
					}
					_, _ = listen.WriteTo(out, to)
					stats.add(0, 1)
				}
			}(up, from)
		}
		s.last = time.Now()
		up := s.up
		mu.Unlock()
		if w, ok := up.(interface{ Write([]byte) (int, error) }); ok {
			_, _ = w.Write(buf[:n])
			stats.add(0, 1)
		}
	}
}

// closeAll stops a set of forwarders.
func closeAll(fs []*forwarder) {
	for _, f := range fs {
		f.Close()
	}
}

// senderFilter turns an address check into a check of a UDP packet's sender (nil: everyone).
func senderFilter(allow func(netip.Addr) bool) func(net.Addr) bool {
	if allow == nil {
		return nil
	}
	return func(a net.Addr) bool {
		ua, ok := a.(*net.UDPAddr)
		if !ok {
			return false
		}
		ip, ok := netip.AddrFromSlice(ua.IP)
		return ok && allow(ip.Unmap())
	}
}

// startHostShare forwards overlay traffic on the given ports to the local world. With allow set,
// only packets from those overlay addresses reach the world (the members of that world); every
// other device on the Sharever Network is dropped.
func startHostShare(tnet *netstack.Net, self netip.Addr, ports []uint16, stats *MirrorStats, allow func(netip.Addr) bool) ([]*forwarder, error) {
	from := senderFilter(allow)
	var out []*forwarder
	for _, p := range ports {
		l, err := tnet.ListenUDPAddrPort(netip.AddrPortFrom(self, p))
		if err != nil {
			closeAll(out)
			return nil, fmt.Errorf("share port %d: %w", p, err)
		}
		local := &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1), Port: int(p)}
		out = append(out, forwardUDP(l, func() (packetConn, error) {
			c, err := net.DialUDP("udp4", nil, local)
			if err != nil {
				return nil, err
			}
			return udpConnAdapter{c}, nil
		}, from, stats, nil))
	}
	return out, nil
}

// startMirror listens on this PC and carries traffic to the host through the tunnel.
func startMirror(tnet *netstack.Net, host netip.Addr, ports []PortMap, tag string, stats *MirrorStats) ([]*forwarder, error) {
	own := ownAddresses()
	allow := func(a net.Addr) bool { // only programs on this PC, never the friend's whole LAN
		ua, ok := a.(*net.UDPAddr)
		if !ok {
			return false
		}
		ip, _ := netip.AddrFromSlice(ua.IP.To4())
		return ip.IsLoopback() || own[ip]
	}
	remap := map[uint16]uint16{}
	for _, p := range ports {
		if p.Local != p.Remote {
			remap[p.Remote] = p.Local
		}
	}
	onReply := func(b []byte) []byte {
		if len(remap) > 0 {
			rewriteA2SPort(b, remap)
		}
		return tagA2SName(b, tag)
	}
	var out []*forwarder
	for _, p := range ports {
		l, err := net.ListenUDP("udp4", &net.UDPAddr{IP: mirrorIP, Port: int(p.Local)})
		if err != nil {
			closeAll(out)
			return nil, fmt.Errorf("UDP port %d is already used on this PC (is your own ARK server running? map it, e.g. --ports 17777=7777,17778=7778,27016=27015): %w", p.Local, err)
		}
		remote := netip.AddrPortFrom(host, p.Remote)
		out = append(out, forwardUDP(udpConnAdapter{l}, func() (packetConn, error) {
			c, err := tnet.DialUDPAddrPort(netip.AddrPort{}, remote)
			if err != nil {
				return nil, err
			}
			return c, nil
		}, allow, stats, onReply))
	}
	return out, nil
}

type udpConnAdapter struct{ *net.UDPConn }

func (u udpConnAdapter) ReadFrom(b []byte) (int, net.Addr, error) { return u.UDPConn.ReadFrom(b) }

func ownAddresses() map[netip.Addr]bool {
	out := map[netip.Addr]bool{}
	addrs, _ := net.InterfaceAddrs()
	for _, a := range addrs {
		if ipn, ok := a.(*net.IPNet); ok {
			if ip, ok := netip.AddrFromSlice(ipn.IP.To4()); ok {
				out[ip] = true
			}
		}
	}
	return out
}

// mirrorIP is the address the mirrored game ports listen on: every interface in netd (nil), loopback in
// tests, so a test run never makes Windows ask to allow the test binary through the firewall.
var mirrorIP net.IP
