package main

import (
	"net"
	"testing"

	"golang.zx2c4.com/wireguard/conn"
)

func TestHeardCountsHandshakes(t *testing.T) {
	b := &heardBind{Bind: &hearingBind{&stumblingBind{errs: []error{connReset, connReset, net.ErrClosed}}}}
	fns, _, _ := b.Open(0)
	packets, sizes, eps := [][]byte{make([]byte, 200)}, make([]int, 1), make([]conn.Endpoint, 1)
	packets[0][0] = 1 // a handshake's opening message
	for range 2 {
		if n, err := fns[0](packets, sizes, eps); n != 0 || err != nil {
			t.Fatalf("got %d, %v", n, err)
		}
	}
	if _, err := fns[0](packets, sizes, eps); err != net.ErrClosed {
		t.Fatalf("a closed socket must end it, got %v", err)
	}
	if n, err := fns[0](packets, sizes, eps); n != 1 || err != nil || b.Handshakes.Load() != 1 {
		t.Fatalf("got %d, %v, %d handshakes", n, err, b.Handshakes.Load())
	}
}
