//go:build lantrial

package main

// The LAN trial package on real Windows: LAN_TRIAL_DIR is the unzipped package. Its Inditas.cmd runs as it
// would for a person, against a second member that lives in this process (WireGuard over netstack).
// Needs administrator rights and wintun.dll, so it only runs when asked for with -tags lantrial.

import (
	"context"
	"fmt"
	"io"
	"net"
	"net/netip"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"
	"sync"
	"syscall"
	"testing"
	"time"

	"golang.org/x/sys/windows"
	"golang.zx2c4.com/wireguard/conn"
	"golang.zx2c4.com/wireguard/device"
	"golang.zx2c4.com/wireguard/tun/netstack"
)

type screen struct {
	mu sync.Mutex
	b  strings.Builder
}

func (s *screen) Write(p []byte) (int, error) { s.mu.Lock(); defer s.mu.Unlock(); return s.b.Write(p) }
func (s *screen) text() string                { s.mu.Lock(); defer s.mu.Unlock(); return s.b.String() }

func (s *screen) wait(t *testing.T, pattern string, limit time.Duration) string {
	t.Helper()
	re := regexp.MustCompile(pattern)
	for end := time.Now().Add(limit); time.Now().Before(end); time.Sleep(100 * time.Millisecond) {
		if m := re.FindStringSubmatch(s.text()); m != nil {
			return m[len(m)-1]
		}
	}
	t.Fatalf("never saw %q on screen", pattern)
	return ""
}

func ruleExists(name string) bool {
	return exec.Command("netsh", "advfirewall", "firewall", "show", "rule", "name="+name).Run() == nil
}

func TestWindowsLANTrial(t *testing.T) {
	const partnerPort = 51900
	// Connect's own rule must outlive the trial.
	const connectRule = "Sharever Network"
	if out, err := exec.Command("netsh", "advfirewall", "firewall", "add", "rule", "name="+connectRule, "dir=in", "action=allow", "protocol=UDP", "localport=51888").CombinedOutput(); err != nil {
		t.Fatal(string(out))
	}
	defer exec.Command("netsh", "advfirewall", "firewall", "delete", "rule", "name="+connectRule).Run()

	priv, err := NewPrivateKey()
	if err != nil {
		t.Fatal(err)
	}
	partner := OverlayAddress(priv.Public())
	partnerCode := Invite{Version: 1, Name: "Partner", PublicKey: priv.Public().String(), Endpoints: localEndpoints(partnerPort)}.Encode()

	out := &screen{}
	defer func() { t.Log("screen:\n" + regexp.MustCompile(`SHN1\.\S+`).ReplaceAllString(out.text(), "SHN1.…")) }()
	cmd := exec.Command("cmd.exe", "/c", filepath.Join(os.Getenv("LAN_TRIAL_DIR"), "Inditas.cmd"))
	cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: windows.CREATE_NEW_PROCESS_GROUP}
	cmd.Stdout, cmd.Stderr = out, out
	for _, v := range os.Environ() { // PowerShell 7 hands down its own modules; a person's double click doesn't
		if !strings.HasPrefix(strings.ToLower(v), "psmodulepath=") {
			cmd.Env = append(cmd.Env, v)
		}
	}
	in, _ := cmd.StdinPipe()
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	defer exec.Command("taskkill", "/T", "/F", "/PID", fmt.Sprint(cmd.Process.Pid)).Run()

	inv, key, err := DecodeInvite(out.wait(t, `(SHN1\.\S+)\s`, 40*time.Second))
	if err != nil {
		t.Fatal(err)
	}
	self := OverlayAddress(key)
	tdev, tnet, err := netstack.CreateNetTUN([]netip.Addr{partner}, nil, mtu)
	if err != nil {
		t.Fatal(err)
	}
	dev := device.NewDevice(tdev, conn.NewDefaultBind(), device.NewLogger(device.LogLevelError, "partner: "))
	defer dev.Close()
	if err := dev.IpcSet(fmt.Sprintf("private_key=%s\nlisten_port=%d\npublic_key=%s\nallowed_ip=%s/32\nendpoint=%s\npersistent_keepalive_interval=5\n",
		priv.Hex(), partnerPort, key.Hex(), self, inv.Endpoints[0])); err != nil {
		t.Fatal(err)
	}
	if err := dev.Up(); err != nil {
		t.Fatal(err)
	}
	fmt.Fprintf(in, "%s\r\n\r\n", partnerCode)
	out.wait(t, `Connected to "Partner"`, 60*time.Second)
	if !ruleExists(firewallRule) {
		t.Error("the trial's firewall rule is missing while it runs")
	}

	t.Run("friend joins by TCP", func(t *testing.T) {
		ln, err := net.Listen("tcp4", ":7777")
		if err != nil {
			t.Fatal(err)
		}
		defer ln.Close()
		got := make(chan int64, 1)
		go func() {
			c, err := ln.Accept()
			if err != nil {
				return
			}
			n, _ := io.Copy(io.Discard, c)
			got <- n
			c.Close()
		}()
		ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		c, err := tnet.DialContextTCPAddrPort(ctx, netip.AddrPortFrom(self, 7777))
		if err != nil {
			t.Fatal(err)
		}
		c.Write(make([]byte, 5_000_000))
		c.Close()
		select {
		case n := <-got:
			if n != 5_000_000 {
				t.Errorf("%d bytes arrived", n)
			}
		case <-time.After(15 * time.Second):
			t.Error("the data never arrived")
		}
	})
	t.Run("this PC joins by TCP", func(t *testing.T) {
		ln, err := tnet.ListenTCP(&net.TCPAddr{Port: 25565})
		if err != nil {
			t.Fatal(err)
		}
		defer ln.Close()
		go func() {
			if c, err := ln.Accept(); err == nil {
				io.Copy(c, c)
				c.Close()
			}
		}()
		c, err := net.DialTimeout("tcp4", netip.AddrPortFrom(partner, 25565).String(), 10*time.Second)
		if err != nil {
			t.Fatal(err)
		}
		defer c.Close()
		c.SetDeadline(time.Now().Add(10 * time.Second))
		c.Write([]byte("hello"))
		b := make([]byte, 5)
		if _, err := io.ReadFull(c, b); err != nil || string(b) != "hello" {
			t.Errorf("%q %v", b, err)
		}
	})
	t.Run("blocked game is named", func(t *testing.T) {
		exe, _ := os.Executable()
		const rule = "Sharever test block"
		if out, err := exec.Command("netsh", "advfirewall", "firewall", "add", "rule", "name="+rule, "dir=in", "action=block",
			"protocol=TCP", "profile=any", "program="+exe).CombinedOutput(); err != nil {
			t.Fatal(string(out))
		}
		defer exec.Command("netsh", "advfirewall", "firewall", "delete", "rule", "name="+rule).Run()
		ln, err := net.Listen("tcp4", ":25570")
		if err != nil {
			t.Fatal(err)
		}
		defer ln.Close()
		for _, port := range []uint16{25570, 25571} {
			ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
			c, err := tnet.DialContextTCPAddrPort(ctx, netip.AddrPortFrom(self, port))
			cancel()
			t.Logf("port %d: %v", port, err)
			if err == nil {
				c.Close()
				t.Errorf("port %d answered", port)
			}
		}
		out.wait(t, `port (25570), and Windows Firewall on THIS PC blocked it`, 5*time.Second)
	})
	t.Run("file sharing is refused", func(t *testing.T) {
		if c, err := net.DialTimeout("tcp4", self.String()+":445", 3*time.Second); err != nil {
			t.Skip("this Windows shares no files, so there is nothing to refuse:", err)
		} else {
			c.Close()
		}
		ctx, cancel := context.WithTimeout(context.Background(), 4*time.Second)
		defer cancel()
		if c, err := tnet.DialContextTCPAddrPort(ctx, netip.AddrPortFrom(self, 445)); err == nil {
			c.Close()
			t.Error("a member reached this PC's file sharing")
		}
	})
	for name, dst := range map[string]string{"game port": partner.String() + ":34197", "LAN search": "255.255.255.255:24642",
		"subnet search": "10.77.255.255:9999", "Minecraft LAN list": minecraftLAN.String() + ":4445"} {
		t.Run(name, func(t *testing.T) {
			to := net.UDPAddrFromAddrPort(netip.MustParseAddrPort(dst))
			srv, err := tnet.ListenUDP(&net.UDPAddr{Port: to.Port})
			if err != nil {
				t.Fatal(err)
			}
			defer srv.Close()
			go func() {
				b := make([]byte, 2000)
				for {
					n, from, err := srv.ReadFrom(b)
					if err != nil {
						return
					}
					srv.WriteTo(append([]byte("re:"), b[:n]...), from)
				}
			}()
			lost := []int{}
			for i := range 20 { // a new socket each time, as a game's search does
				c, err := net.ListenUDP("udp4", nil)
				if err != nil {
					t.Fatal(err)
				}
				if _, err := c.WriteToUDP([]byte("hi"), to); err != nil {
					t.Fatal(err)
				}
				c.SetReadDeadline(time.Now().Add(time.Second))
				b := make([]byte, 100)
				n, from, err := c.ReadFromUDPAddrPort(b)
				c.Close()
				if err != nil || string(b[:n]) != "re:hi" || from.Addr().Unmap() != partner {
					t.Logf("try %d: %q from %v: %v", i, b[:n], from, err)
					lost = append(lost, i)
				}
				time.Sleep(100 * time.Millisecond)
			}
			if len(lost) > 0 {
				routes, _ := exec.Command("route", "print", "-4").CombinedOutput()
				t.Errorf("lost %d of 20: %v\n%s", len(lost), lost, routes)
			}
		})
	}

	if err := windows.GenerateConsoleCtrlEvent(windows.CTRL_BREAK_EVENT, uint32(cmd.Process.Pid)); err != nil {
		t.Fatal(err)
	}
	out.wait(t, `Stopping Sharever Network`, 10*time.Second)
	time.Sleep(3 * time.Second)
	if ruleExists(firewallRule) {
		t.Error("the trial left its firewall rule behind")
	}
	if !ruleExists(connectRule) {
		t.Error("the trial removed Connect's own firewall rule")
	}
	if ifc, err := net.InterfaceByName(adapterName); err == nil {
		t.Errorf("the network card is still there: %v", ifc)
	}
}
