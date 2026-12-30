package main

// Broadcast fan-out for the Sharever Network adapter.
//
// WireGuard is a layer 3 tunnel: it only delivers packets whose destination
// belongs to a peer. Game LAN discovery (ARK and other Steam titles send an
// A2S_INFO query to 255.255.255.255:27015-27020) would therefore be dropped.
// This wrapper sits between the virtual adapter and the WireGuard device.
// Every IPv4 broadcast the operating system routes into the adapter is turned
// into one unicast copy per connected peer. The source address and port stay
// untouched, so the server answers the querying game directly over the tunnel
// and the game lists the server under its Sharever Network address.

import (
	"encoding/binary"
	"errors"
	"net/netip"
	"os"
	"sync"
	"sync/atomic"

	"golang.zx2c4.com/wireguard/tun"
)

const maxPacket = 65535

// Minecraft Java announces an "Open to LAN" world to this group (port 4445). A copy sent straight to the
// member's address reaches the same listening socket.
var minecraftLAN = netip.AddrFrom4([4]byte{224, 0, 2, 60})

type packet struct {
	data []byte
	err  error
}

type FanoutStats struct {
	Broadcasts   atomic.Uint64 // broadcast packets seen on the adapter
	CopiesSent   atomic.Uint64 // unicast copies handed to WireGuard
	NoPeers      atomic.Uint64 // broadcasts dropped because nobody was connected
	DiscoveryHit atomic.Uint64 // broadcasts aimed at Steam query ports 27015-27020
	Refused      atomic.Uint64 // packets from members that this PC doesn't accept (lanfilter.go)
}

type FanoutTUN struct {
	tun.Device
	self      netip.Addr
	broadcast netip.Addr // directed broadcast of the overlay subnet
	peers     atomic.Pointer[[]netip.Addr]
	queue     chan packet
	pending   error // error to report on the next Read (only the device's reader goroutine reads)
	closeOnce sync.Once
	closed    chan struct{}
	Stats     FanoutStats
	doors     doorWatch
}

func NewFanoutTUN(inner tun.Device, self netip.Addr, overlay netip.Prefix) *FanoutTUN {
	f := &FanoutTUN{
		Device:    inner,
		self:      self,
		broadcast: directedBroadcast(overlay),
		queue:     make(chan packet, 256),
		closed:    make(chan struct{}),
	}
	empty := []netip.Addr{}
	f.peers.Store(&empty)
	go f.pump()
	return f
}

// SetPeers replaces the list of overlay addresses that receive broadcast copies.
func (f *FanoutTUN) SetPeers(peers []netip.Addr) {
	list := append([]netip.Addr(nil), peers...)
	f.peers.Store(&list)
}

func directedBroadcast(p netip.Prefix) netip.Addr {
	a := p.Masked().Addr().As4()
	host := uint32(1)<<(32-p.Bits()) - 1
	v := binary.BigEndian.Uint32(a[:]) | host
	binary.BigEndian.PutUint32(a[:], v)
	return netip.AddrFrom4(a)
}

func (f *FanoutTUN) pump() {
	batch := f.Device.BatchSize()
	bufs := make([][]byte, batch)
	sizes := make([]int, batch)
	for i := range bufs {
		bufs[i] = make([]byte, maxPacket)
	}
	for {
		n, err := f.Device.Read(bufs, sizes, 0)
		for i := 0; i < n; i++ {
			for _, out := range f.expand(bufs[i][:sizes[i]]) {
				select {
				case f.queue <- packet{data: out}:
				case <-f.closed:
					return
				}
			}
		}
		if err != nil {
			if errors.Is(err, tun.ErrTooManySegments) {
				continue
			}
			select {
			case f.queue <- packet{err: err}:
			case <-f.closed:
			}
			if errors.Is(err, os.ErrClosed) || n == 0 {
				return
			}
		}
	}
}

// expand returns the packets to hand to WireGuard for one packet read from the adapter.
func (f *FanoutTUN) expand(pkt []byte) [][]byte {
	f.doors.answered(pkt)
	if !f.isBroadcast(pkt) {
		return [][]byte{append([]byte(nil), pkt...)}
	}
	f.Stats.Broadcasts.Add(1)
	if isSteamDiscovery(pkt) {
		f.Stats.DiscoveryHit.Add(1)
	}
	peers := *f.peers.Load()
	if len(peers) == 0 {
		f.Stats.NoPeers.Add(1)
		return nil
	}
	out := make([][]byte, 0, len(peers))
	for _, peer := range peers {
		cp := append([]byte(nil), pkt...)
		if rewriteDestination(cp, peer) {
			out = append(out, cp)
		}
	}
	f.Stats.CopiesSent.Add(uint64(len(out)))
	return out
}

func (f *FanoutTUN) isBroadcast(pkt []byte) bool {
	if len(pkt) < 20 || pkt[0]>>4 != 4 {
		return false
	}
	dst := netip.AddrFrom4([4]byte(pkt[16:20]))
	src := netip.AddrFrom4([4]byte(pkt[12:16]))
	if src != f.self {
		return false // only forward what this machine itself originated
	}
	return dst == netip.AddrFrom4([4]byte{255, 255, 255, 255}) || dst == f.broadcast || dst == minecraftLAN
}

func isSteamDiscovery(pkt []byte) bool {
	ihl := int(pkt[0]&0x0f) * 4
	if pkt[9] != 17 || len(pkt) < ihl+8 {
		return false
	}
	port := binary.BigEndian.Uint16(pkt[ihl+2 : ihl+4])
	return port >= 27015 && port <= 27020
}

// Read delivers queued packets to the WireGuard device.
func (f *FanoutTUN) Read(bufs [][]byte, sizes []int, offset int) (int, error) {
	if f.pending != nil {
		err := f.pending
		f.pending = nil
		return 0, err
	}
	var first packet
	select {
	case first = <-f.queue:
	case <-f.closed:
		return 0, os.ErrClosed
	}
	if first.err != nil {
		return 0, first.err
	}
	n := 0
	put := func(p []byte) {
		sizes[n] = copy(bufs[n][offset:], p)
		n++
	}
	put(first.data)
	for n < len(bufs) {
		select {
		case p := <-f.queue:
			if p.err != nil {
				f.pending = p.err // deliver what we have; report the error next time
				return n, nil
			}
			put(p.data)
		default:
			return n, nil
		}
	}
	return n, nil
}

// Write hands packets from members to Windows, without the ones lanAllows refuses.
func (f *FanoutTUN) Write(bufs [][]byte, offset int) (int, error) {
	pass := make([][]byte, 0, len(bufs))
	for _, b := range bufs {
		if len(b) > offset && lanAllows(b[offset:]) {
			f.doors.asked(b[offset:])
			pass = append(pass, b)
		} else {
			f.Stats.Refused.Add(1)
		}
	}
	if len(pass) > 0 {
		if _, err := f.Device.Write(pass, offset); err != nil {
			return 0, err
		}
	}
	return len(bufs), nil
}

func (f *FanoutTUN) Close() error {
	f.closeOnce.Do(func() { close(f.closed) })
	return f.Device.Close()
}

// rewriteDestination sets a new IPv4 destination and repairs the IPv4 and UDP/TCP checksums.
func rewriteDestination(pkt []byte, dst netip.Addr) bool {
	if len(pkt) < 20 || !dst.Is4() {
		return false
	}
	ihl := int(pkt[0]&0x0f) * 4
	if ihl < 20 || len(pkt) < ihl {
		return false
	}
	d := dst.As4()
	copy(pkt[16:20], d[:])
	pkt[10], pkt[11] = 0, 0
	binary.BigEndian.PutUint16(pkt[10:12], ^fold(sum(pkt[:ihl], 0)))

	fragOffset := binary.BigEndian.Uint16(pkt[6:8]) & 0x1fff
	if fragOffset != 0 {
		return true // later fragments carry no transport header
	}
	total := int(binary.BigEndian.Uint16(pkt[2:4]))
	if total > len(pkt) || total < ihl {
		return false
	}
	seg := pkt[ihl:total]
	switch pkt[9] {
	case 17: // UDP
		if len(seg) < 8 {
			return false
		}
		if binary.BigEndian.Uint16(seg[6:8]) == 0 {
			return true // checksum disabled by sender
		}
		seg[6], seg[7] = 0, 0
		c := ^fold(sum(seg, pseudo(pkt, 17, len(seg))))
		if c == 0 {
			c = 0xffff
		}
		binary.BigEndian.PutUint16(seg[6:8], c)
	case 6: // TCP (broadcast TCP does not exist, kept for completeness)
		if len(seg) < 20 {
			return false
		}
		seg[16], seg[17] = 0, 0
		binary.BigEndian.PutUint16(seg[16:18], ^fold(sum(seg, pseudo(pkt, 6, len(seg)))))
	}
	return true
}

func pseudo(pkt []byte, proto byte, length int) uint32 {
	s := sum(pkt[12:20], 0)
	return s + uint32(proto) + uint32(length)
}

func sum(b []byte, initial uint32) uint32 {
	s := initial
	for len(b) >= 2 {
		s += uint32(binary.BigEndian.Uint16(b))
		b = b[2:]
	}
	if len(b) == 1 {
		s += uint32(b[0]) << 8
	}
	return s
}

func fold(s uint32) uint16 {
	for s>>16 != 0 {
		s = s&0xffff + s>>16
	}
	return uint16(s)
}
