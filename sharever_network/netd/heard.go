package main

import (
	"errors"
	"fmt"
	"net"
	"sync/atomic"
	"time"

	"golang.zx2c4.com/wireguard/conn"
)

// heardBind counts the WireGuard handshakes that reach this PC. WireGuard drops one from an unknown key
// without a word, which looks the same as a router that lets nothing in.
//
// It also keeps this PC hearing: Windows reports "nobody is there" for a packet this PC sent (WSAECONNRESET) as an
// error of the next receive, and WireGuard stops receiving for good at the first such error. A PC that called a
// friend a moment too early then never heard them again.
type heardBind struct {
	conn.Bind
	Handshakes atomic.Uint64
}

func (b *heardBind) Open(port uint16) ([]conn.ReceiveFunc, uint16, error) {
	fns, actual, err := b.Bind.Open(port)
	for i, fn := range fns {
		failures := 0
		fns[i] = func(packets [][]byte, sizes []int, eps []conn.Endpoint) (int, error) {
			n, err := fn(packets, sizes, eps)
			if err == nil {
				failures = 0
			} else if failures++; !errors.Is(err, net.ErrClosed) && failures < 500 {
				time.Sleep(10 * time.Millisecond) // a socket that is really broken gets five seconds
				return 0, nil
			}
			for j := range n {
				if sizes[j] == 148 && packets[j][0] == 1 { // a handshake's opening message
					b.Handshakes.Add(1)
				}
			}
			return n, err
		}
	}
	return fns, actual, err
}

func searchHint(heard, rx uint64, friend string) string {
	if heard > 0 && rx == 0 {
		return "Someone's request arrives here, but it doesn't match the codes. Both close the window, start again and swap new codes."
	}
	return fmt.Sprintf("Nothing arrives from %s. Is their window open, with your code pasted? If yes, a router, VPN or firewall is in the way.", friend)
}
