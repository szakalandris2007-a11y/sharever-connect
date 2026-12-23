package main

import (
	"testing"

	"gvisor.dev/gvisor/pkg/tcpip"
	"gvisor.dev/gvisor/pkg/tcpip/transport/tcp"
)

// TCP in the tunnel uses classic SACK recovery, not gVisor's RACK (see tuneTunnelTCP): with RACK, a save sent
// through the relay was three quarters resends. TestTransferSpeedRelay is the end-to-end check.
func TestTunnelTCPUsesClassicLossRecovery(t *testing.T) {
	pk, _ := NewPrivateKey()
	e, err := NewEngine(EngineConfig{Port: freeUDPPort(t)}, pk, "T")
	if err != nil {
		t.Fatal(err)
	}
	defer e.Close()
	st, err := tunnelStack(e.tnet)
	if err != nil {
		t.Fatal(err)
	}
	var got tcpip.TCPRecovery
	if e := st.TransportProtocolOption(tcp.ProtocolNumber, &got); e != nil {
		t.Fatal(e)
	}
	if got != 0 {
		t.Fatalf("tunnel TCP loss detection = %d, want 0 (classic SACK recovery, RACK off)", got)
	}
}

func TestTuneTunnelTCPWithoutNetstackIsAnError(t *testing.T) {
	if err := tuneTunnelTCP(nil); err == nil {
		t.Fatal("no netstack: want an error, not a crash")
	}
}
