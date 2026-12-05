package main

// Minimal STUN (RFC 5389) binding client used to learn this machine's public UDP address.

import (
	"crypto/rand"
	"encoding/binary"
	"errors"
	"net"
	"net/netip"
	"time"
)

const stunCookie = 0x2112A442

var stunServers = []string{"stun.cloudflare.com:3478", "stun.l.google.com:19302"}

func stunRequest() ([]byte, [12]byte) {
	var tx [12]byte
	_, _ = rand.Read(tx[:])
	msg := make([]byte, 20)
	binary.BigEndian.PutUint16(msg[0:2], 0x0001)
	binary.BigEndian.PutUint32(msg[4:8], stunCookie)
	copy(msg[8:20], tx[:])
	return msg, tx
}

func parseStunResponse(b []byte, tx [12]byte) (netip.AddrPort, error) {
	if len(b) < 20 || binary.BigEndian.Uint16(b[0:2]) != 0x0101 ||
		binary.BigEndian.Uint32(b[4:8]) != stunCookie || [12]byte(b[8:20]) != tx {
		return netip.AddrPort{}, errors.New("not a matching STUN success response")
	}
	attrs := b[20:]
	if l := int(binary.BigEndian.Uint16(b[2:4])); l < len(attrs) {
		attrs = attrs[:l]
	}
	var mapped netip.AddrPort
	for len(attrs) >= 4 {
		typ := binary.BigEndian.Uint16(attrs[0:2])
		l := int(binary.BigEndian.Uint16(attrs[2:4]))
		if len(attrs) < 4+l {
			break
		}
		v := attrs[4 : 4+l]
		if len(v) >= 8 && v[1] == 0x01 { // IPv4
			port := binary.BigEndian.Uint16(v[2:4])
			ip := [4]byte(v[4:8])
			switch typ {
			case 0x0020: // XOR-MAPPED-ADDRESS
				port ^= stunCookie >> 16
				var c [4]byte
				binary.BigEndian.PutUint32(c[:], stunCookie)
				for i := range ip {
					ip[i] ^= c[i]
				}
				return netip.AddrPortFrom(netip.AddrFrom4(ip), port), nil
			case 0x0001: // MAPPED-ADDRESS
				mapped = netip.AddrPortFrom(netip.AddrFrom4(ip), port)
			}
		}
		attrs = attrs[4+(l+3)&^3:]
	}
	if mapped.IsValid() {
		return mapped, nil
	}
	return netip.AddrPort{}, errors.New("STUN response had no IPv4 address")
}

// stunDiscover asks the public STUN servers for this socket's public address.
func stunDiscover(conn *net.UDPConn) (netip.AddrPort, error) {
	return stunQuery(conn, stunServers)
}

// natIsEasy asks a second STUN server: the same public port for different
// destinations means direct links can be punched; a different port means the
// relay will likely be needed.
func natIsEasy(conn *net.UDPConn, first netip.AddrPort) (bool, bool) {
	for i, server := range stunServers {
		if i == 0 {
			continue
		}
		if ap, err := stunQuery(conn, []string{server}); err == nil && ap.Addr() == first.Addr() {
			return ap.Port() == first.Port(), true
		}
	}
	return false, false
}

func stunQuery(conn *net.UDPConn, servers []string) (netip.AddrPort, error) {
	var lastErr error = errors.New("no STUN server answered")
	for _, server := range servers {
		addr, err := net.ResolveUDPAddr("udp4", server)
		if err != nil {
			lastErr = err
			continue
		}
		for attempt := 0; attempt < 3; attempt++ {
			req, tx := stunRequest()
			if _, err := conn.WriteToUDP(req, addr); err != nil {
				lastErr = err
				break
			}
			_ = conn.SetReadDeadline(time.Now().Add(1200 * time.Millisecond))
			buf := make([]byte, 1500)
			for {
				n, _, err := conn.ReadFromUDP(buf)
				if err != nil {
					lastErr = err
					break
				}
				if ap, err := parseStunResponse(buf[:n], tx); err == nil {
					_ = conn.SetReadDeadline(time.Time{})
					return ap, nil
				}
			}
		}
	}
	_ = conn.SetReadDeadline(time.Time{})
	return netip.AddrPort{}, lastErr
}
