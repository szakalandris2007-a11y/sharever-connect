package main

import (
	"fmt"
	"reflect"
	"unsafe"

	"golang.zx2c4.com/wireguard/tun/netstack"
	"gvisor.dev/gvisor/pkg/tcpip"
	"gvisor.dev/gvisor/pkg/tcpip/stack"
	"gvisor.dev/gvisor/pkg/tcpip/transport/tcp"
)

// tuneTunnelTCP sets how TCP inside the tunnel (save transfers, the transfer port) finds lost segments.
//
// gVisor's netstack starts with RACK loss detection on. Through the relay it marked segments lost that
// arrived fine: a 16 MB save sent 49,000 segments of which 36,000 were resends (4.5 Mbit/s instead of the
// paced 12), and the resends overran the relay's per-member limit, which game traffic shares. Classic SACK
// recovery (three duplicate ACKs, then the retransmission timer) resends only what is lost: 13,300 segments,
// none resent, nothing dropped by the relay.
//
// wireguard's netstack keeps its gVisor stack in an unexported field; it is read by name and type, and a
// later wireguard version without it is an error the caller logs, not a crash.
func tuneTunnelTCP(tnet *netstack.Net) error {
	st, err := tunnelStack(tnet)
	if err != nil {
		return err
	}
	classic := tcpip.TCPRecovery(0)
	if e := st.SetTransportProtocolOption(tcp.ProtocolNumber, &classic); e != nil {
		return fmt.Errorf("tunnel TCP loss detection: %v", e)
	}
	return nil
}

func tunnelStack(tnet *netstack.Net) (*stack.Stack, error) {
	if tnet == nil {
		return nil, fmt.Errorf("tunnel TCP: no netstack")
	}
	field := reflect.ValueOf(tnet).Elem().FieldByName("stack")
	if !field.IsValid() || field.Type() != reflect.TypeOf((*stack.Stack)(nil)) || field.IsNil() {
		return nil, fmt.Errorf("tunnel TCP: this wireguard netstack has no gVisor stack field")
	}
	return (*stack.Stack)(unsafe.Pointer(field.Pointer())), nil
}
