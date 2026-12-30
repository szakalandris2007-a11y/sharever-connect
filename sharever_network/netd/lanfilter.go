package main

// What members of a virtual LAN may not reach on each other's PCs. The LAN mode carries any game, so it can't
// allow known game ports only; it refuses the Windows services that a home network would open instead: file
// sharing, remote desktop, remote management. The check runs on packets coming out of the tunnel, before
// Windows sees them, so it doesn't depend on the PC's firewall.

import "encoding/binary"

var refusedTCP = map[uint16]bool{
	22: true, 23: true, // SSH, Telnet
	135: true, 139: true, 445: true, // RPC, NetBIOS, SMB file sharing
	593: true, 2179: true, 3389: true, // RPC over HTTP, Hyper-V console, remote desktop
	5357: true, 5358: true, // Windows device services
	5985: true, 5986: true, // WinRM
	47771: true, // Connect's own local API
}

var refusedUDP = map[uint16]bool{
	135: true, 137: true, 138: true, // RPC, NetBIOS
	445: true, 3389: true, // SMB, remote desktop
	1900: true, 3702: true, 5353: true, 5355: true, // SSDP, WS-Discovery, mDNS, LLMNR
}

// lanAllows reports whether a packet from another member may enter this PC. Only whole or first-fragment
// TCP and UDP and plain echo pass; anything it can't read is refused.
func lanAllows(pkt []byte) bool {
	if len(pkt) < 20 || pkt[0]>>4 != 4 {
		return false
	}
	ihl := int(pkt[0]&0x0f) * 4
	if ihl < 20 || len(pkt) < ihl {
		return false
	}
	proto := pkt[9]
	if offset := binary.BigEndian.Uint16(pkt[6:8]) & 0x1fff; offset != 0 {
		// A later fragment is useless without its first one, which was checked. Offsets 1 and 2 could
		// rewrite the ports of that first one, and TCP never needs fragments here.
		return proto == 17 && offset > 2
	}
	switch proto {
	case 1: // ICMP: echo, unreachable (path MTU), time exceeded
		if len(pkt) < ihl+8 {
			return false
		}
		t := pkt[ihl]
		return t == 0 || t == 3 || t == 8 || t == 11
	case 6:
		return len(pkt) >= ihl+20 && !refusedTCP[binary.BigEndian.Uint16(pkt[ihl+2:ihl+4])]
	case 17:
		if len(pkt) < ihl+8 {
			return false
		}
		return !refusedUDP[binary.BigEndian.Uint16(pkt[ihl+2:ihl+4])]
	}
	return false
}
