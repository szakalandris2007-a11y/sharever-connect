package main

import (
	"errors"
	"net"
	"syscall"
	"time"

	"golang.zx2c4.com/wireguard/conn"
)

// hearingBind keeps this PC hearing. Windows reports "nobody is there" for a packet this PC sent as an error of the
// next receive, and WireGuard stops receiving for good at the first such error: a PC that called a friend a moment
// too early never heard anyone again.
type hearingBind struct{ conn.Bind }

const (
	hearingPause = 10 * time.Millisecond
	brokenAfter  = 500 // a socket that is really broken gets five seconds
	manyNobodies = 100 // unreachable friends in a row before each one waits too, so nothing can spin
)

func (b *hearingBind) Open(port uint16) ([]conn.ReceiveFunc, uint16, error) {
	fns, actual, err := b.Bind.Open(port)
	for i, fn := range fns {
		broken, nobodies := 0, 0
		fns[i] = func(packets [][]byte, sizes []int, eps []conn.Endpoint) (int, error) {
			n, err := fn(packets, sizes, eps)
			switch {
			case err == nil:
				broken, nobodies = 0, 0
				return n, nil
			case errors.Is(err, net.ErrClosed):
				return n, err
			case nobodyThere(err): // says nothing about this socket: the other friends' packets don't wait for it
				if nobodies++; nobodies > manyNobodies {
					time.Sleep(hearingPause)
				}
				return 0, nil
			}
			if broken++; broken >= brokenAfter {
				return n, err
			}
			time.Sleep(hearingPause)
			return 0, nil
		}
	}
	return fns, actual, err
}

// nobodyThere tells Windows' answers for a packet that found nobody from a fault of this PC's own socket:
// WSAENETUNREACH, WSAENETRESET, WSAECONNRESET and WSAEHOSTUNREACH (only the numbers exist on every system).
func nobodyThere(err error) bool {
	var code syscall.Errno
	if !errors.As(err, &code) {
		return false
	}
	switch code {
	case 10051, 10052, 10054, 10065:
		return true
	}
	return false
}
