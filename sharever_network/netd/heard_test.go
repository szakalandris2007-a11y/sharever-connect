package main

import (
	"net"
	"syscall"
	"testing"

	"golang.zx2c4.com/wireguard/conn"
)

type stumblingBind struct {
	conn.Bind
	errs []error
}

func (b *stumblingBind) Open(uint16) ([]conn.ReceiveFunc, uint16, error) {
	return []conn.ReceiveFunc{func(packets [][]byte, sizes []int, eps []conn.Endpoint) (int, error) {
		if len(b.errs) > 0 {
			err := b.errs[0]
			b.errs = b.errs[1:]
			return 0, err
		}
		packets[0][0], sizes[0] = 1, 148
		return 1, nil
	}}, 1, nil
}

func TestHeardGoesOnAfterAnUnreachableFriend(t *testing.T) {
	b := &heardBind{Bind: &stumblingBind{errs: []error{syscall.ECONNRESET, syscall.ECONNRESET, nil, net.ErrClosed}}}
	fns, _, _ := b.Open(0)
	packets, sizes, eps := [][]byte{make([]byte, 200)}, make([]int, 1), make([]conn.Endpoint, 1)
	for range 3 {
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
