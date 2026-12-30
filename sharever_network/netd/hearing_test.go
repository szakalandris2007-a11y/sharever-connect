package main

import (
	"errors"
	"net"
	"net/netip"
	"os"
	"strings"
	"syscall"
	"testing"
	"time"

	"golang.zx2c4.com/wireguard/conn"
	"golang.zx2c4.com/wireguard/device"
	"golang.zx2c4.com/wireguard/tun/netstack"
)

const connReset = syscall.Errno(10054) // WSAECONNRESET, as the Windows socket gives it

// stumblingBind fails with errs first, one a call, then hears a packet each time.
type stumblingBind struct {
	conn.Bind
	errs []error
}

func (b *stumblingBind) Open(uint16) ([]conn.ReceiveFunc, uint16, error) {
	return []conn.ReceiveFunc{func(_ [][]byte, sizes []int, _ []conn.Endpoint) (int, error) {
		if len(b.errs) > 0 {
			err := b.errs[0]
			b.errs = b.errs[1:]
			return 1, err // the Windows socket says 1 beside its error
		}
		sizes[0] = 148
		return 1, nil
	}}, 1, nil
}

func hearingOf(t *testing.T, errs ...error) func() (int, error) {
	t.Helper()
	fns, _, err := (&hearingBind{&stumblingBind{errs: errs}}).Open(0)
	if err != nil {
		t.Fatal(err)
	}
	packets, sizes, eps := [][]byte{make([]byte, 200)}, make([]int, 1), make([]conn.Endpoint, 1)
	return func() (int, error) { return fns[0](packets, sizes, eps) }
}

func repeated(err error, times int) []error {
	errs := make([]error, times)
	for i := range errs {
		errs[i] = err
	}
	return errs
}

func TestHearingGoesOnAfterAnUnreachableFriend(t *testing.T) {
	hear := hearingOf(t, connReset, &net.OpError{Op: "read", Err: os.NewSyscallError("recv", connReset)}, net.ErrClosed)
	for range 2 {
		if n, err := hear(); n != 0 || err != nil {
			t.Fatalf("got %d, %v", n, err)
		}
	}
	if _, err := hear(); err != net.ErrClosed {
		t.Fatalf("a closed socket must end it, got %v", err)
	}
	if n, err := hear(); n != 1 || err != nil {
		t.Fatalf("got %d, %v", n, err)
	}
}

// A friend who left while the world was sending to them: Windows gives one such error for each packet. The others'
// packets don't wait behind them, and no number of them ends the hearing.
func TestUnreachableFriendsDontHoldUpTheOthers(t *testing.T) {
	hear, start := hearingOf(t, repeated(connReset, manyNobodies)...), time.Now()
	for range manyNobodies {
		if n, err := hear(); n != 0 || err != nil {
			t.Fatalf("got %d, %v", n, err)
		}
	}
	if took := time.Since(start); took > manyNobodies*hearingPause/4 {
		t.Fatalf("%d unreachable friends took %v", manyNobodies, took)
	}
	if n, err := hear(); n != 1 || err != nil {
		t.Fatalf("got %d, %v", n, err)
	}
}

func TestABrokenSocketEnds(t *testing.T) {
	broken := errors.New("broken")
	hear, start := hearingOf(t, append(repeated(broken, brokenAfter-1), connReset, broken)...), time.Now()
	for range brokenAfter { // the unreachable friend in between counts as neither a fault nor a success
		if n, err := hear(); n != 0 || err != nil {
			t.Fatalf("got %d, %v after %v", n, err, time.Since(start))
		}
	}
	if _, err := hear(); err != broken {
		t.Fatalf("it must end, got %v", err)
	}
}

// deafBind gives one "nobody is there" before it hears anything, over a real socket.
type deafBind struct{ loopbackBind }

func (b *deafBind) Open(port uint16) ([]conn.ReceiveFunc, uint16, error) {
	fns, actual, err := b.loopbackBind.Open(port)
	if err != nil {
		return nil, 0, err
	}
	real, first := fns[0], true
	fns[0] = func(packets [][]byte, sizes []int, eps []conn.Endpoint) (int, error) {
		if first {
			first = false
			return 0, connReset
		}
		return real(packets, sizes, eps)
	}
	return fns, actual, nil
}

// WireGuard itself: without hearingBind the caller never gets the answer.
func TestWireGuardHearsAFriendAfterCallingTooEarly(t *testing.T) {
	if hearsTheAnswer(t, &deafBind{}) {
		t.Fatal("WireGuard goes on by itself now: hearingBind isn't needed any more")
	}
	if !hearsTheAnswer(t, &hearingBind{&deafBind{}}) {
		t.Fatal("still deaf")
	}
}

// hearsTheAnswer calls a friend over bind and tells whether anything of their answer came in.
func hearsTheAnswer(t *testing.T, bind conn.Bind) bool {
	t.Helper()
	newDevice := func(bind conn.Bind) (*device.Device, Key) {
		own, err := NewPrivateKey()
		if err != nil {
			t.Fatal(err)
		}
		tunDev, _, err := netstack.CreateNetTUN([]netip.Addr{OverlayAddress(own.Public())}, nil, mtu)
		if err != nil {
			t.Fatal(err)
		}
		dev := device.NewDevice(tunDev, bind, device.NewLogger(device.LogLevelSilent, ""))
		t.Cleanup(dev.Close)
		if err := dev.IpcSet("private_key=" + own.Hex() + "\nlisten_port=0\n"); err != nil {
			t.Fatal(err)
		}
		if err := dev.Up(); err != nil {
			t.Fatal(err)
		}
		return dev, own.Public()
	}
	socket := &loopbackBind{}
	friend, friendKey := newDevice(socket)
	caller, callerKey := newDevice(bind)
	if err := friend.IpcSet("public_key=" + callerKey.Hex() + "\nallowed_ip=0.0.0.0/0\n"); err != nil {
		t.Fatal(err)
	}
	if err := caller.IpcSet("public_key=" + friendKey.Hex() + "\nallowed_ip=0.0.0.0/0\nendpoint=" +
		socket.sock.LocalAddr().String() + "\npersistent_keepalive_interval=1\n"); err != nil {
		t.Fatal(err)
	}
	for deadline := time.Now().Add(3 * time.Second); time.Now().Before(deadline); time.Sleep(20 * time.Millisecond) {
		state, err := caller.IpcGet()
		if err != nil {
			t.Fatal(err)
		}
		if !strings.Contains(state, "rx_bytes=0\n") {
			return true
		}
	}
	return false
}
