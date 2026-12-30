package main

import (
	"encoding/binary"
	"sync"
	"time"
)

// doorWatch notices friends' TCP connections that this PC never answers. Windows Firewall drops them without a
// word when it has a block rule for the game, which wins over the rule this program adds; so does a wrong port.
type doorWatch struct {
	mu      sync.Mutex
	waiting map[uint16]time.Time // port -> first unanswered request
}

const doorPatience = 3 * time.Second

func tcpFlags(pkt []byte) (src, dst uint16, flags byte, ok bool) {
	if len(pkt) < 20 || pkt[0]>>4 != 4 || pkt[9] != 6 {
		return
	}
	ihl := int(pkt[0]&0x0f) * 4
	if ihl < 20 || len(pkt) < ihl+20 {
		return
	}
	return binary.BigEndian.Uint16(pkt[ihl:]), binary.BigEndian.Uint16(pkt[ihl+2:]), pkt[ihl+13], true
}

func (d *doorWatch) asked(pkt []byte) {
	_, port, flags, ok := tcpFlags(pkt)
	if !ok || flags&0x12 != 0x02 { // SYN without ACK
		return
	}
	d.mu.Lock()
	defer d.mu.Unlock()
	if d.waiting == nil {
		d.waiting = map[uint16]time.Time{}
	}
	if _, known := d.waiting[port]; !known && len(d.waiting) < 64 {
		d.waiting[port] = time.Now()
	}
}

func (d *doorWatch) answered(pkt []byte) {
	port, _, flags, ok := tcpFlags(pkt)
	if !ok || flags&0x04 == 0 && flags&0x12 != 0x12 { // RST or SYN+ACK
		return
	}
	d.mu.Lock()
	delete(d.waiting, port)
	d.mu.Unlock()
}

// silent returns, once each, the ports that stayed without an answer.
func (d *doorWatch) silent() []uint16 {
	d.mu.Lock()
	defer d.mu.Unlock()
	var out []uint16
	for port, at := range d.waiting {
		if time.Since(at) > doorPatience {
			out = append(out, port)
			delete(d.waiting, port)
		}
	}
	return out
}

func doorHint(port uint16, listening bool) string {
	if listening {
		return "a friend tried to join on port %d, and Windows Firewall on THIS PC blocked it. Allow the game there, for Private and Public."
	}
	return "a friend tried to join on port %d, but no game is open on it on this PC. Check the port number."
}
