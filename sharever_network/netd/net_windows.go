//go:build windows

package main

import (
	"errors"
	"fmt"
	"net/netip"
	"os"
	"os/exec"
	"strings"
	"syscall"

	"golang.org/x/sys/windows"
	"golang.zx2c4.com/wireguard/tun"
	"golang.zx2c4.com/wireguard/windows/tunnel/winipcfg"
)

// A fixed adapter GUID keeps Windows from creating a new "Network 2, 3, ..." profile on every start.
var adapterGUID = windows.GUID{Data1: 0x5a4e7e11, Data2: 0x5a7e, Data3: 0x4c0e, Data4: [8]byte{0x8a, 0x77, 0x53, 0x48, 0x41, 0x52, 0x45, 0x56}}

// Not "Sharever Network": that is Connect's own rule, and removeFirewall deletes by name.
const firewallRule = "Sharever LAN"

func requireAdmin() error {
	if !windows.GetCurrentProcessToken().IsElevated() {
		return errors.New("run this from a command prompt opened with \"Run as administrator\"")
	}
	return nil
}

func createAdapter() (tun.Device, error) {
	tun.WintunTunnelType = "Sharever"
	g := adapterGUID
	tun.WintunStaticRequestedGUID = &g
	return tun.CreateTUN(adapterName, mtu)
}

func configureAdapter(dev tun.Device, self netip.Addr, overlay netip.Prefix, metric, port int) (func(), error) {
	native, ok := dev.(*tun.NativeTun)
	if !ok {
		return nil, errors.New("unexpected adapter type")
	}
	luid := winipcfg.LUID(native.LUID())
	if err := luid.SetIPAddressesForFamily(windows.AF_INET, []netip.Prefix{netip.PrefixFrom(self, overlay.Bits())}); err != nil {
		return nil, fmt.Errorf("set address: %w", err)
	}
	iface, err := luid.IPInterface(windows.AF_INET)
	if err != nil {
		return nil, fmt.Errorf("read interface: %w", err)
	}
	iface.UseAutomaticMetric = false
	iface.Metric = uint32(metric)
	iface.NLMTU = mtu
	iface.DadTransmits = 0
	iface.RouterDiscoveryBehavior = winipcfg.RouterDiscoveryDisabled
	if err := iface.Set(); err != nil {
		return nil, fmt.Errorf("set interface options: %w", err)
	}
	// Games search the LAN at 255.255.255.255; the fan-out turns that into one copy for each friend.
	// The second address is Minecraft's.
	for _, dst := range []netip.Prefix{netip.MustParsePrefix("255.255.255.255/32"), netip.PrefixFrom(minecraftLAN, 32)} {
		if err := preferRoute(luid, dst); err != nil {
			fmt.Printf("Warning: LAN search to %s may not reach your friends: %v\n", dst.Addr(), err)
		}
	}

	exe, _ := os.Executable()
	removeFirewall()
	rules := [][]string{
		// Traffic between members on the overlay; lanfilter.go has already refused Windows' own services.
		{"name=" + firewallRule, "dir=in", "action=allow", "protocol=any", "profile=any",
			"localip=" + overlay.String(), "remoteip=" + overlay.String()},
		// The encrypted tunnel itself.
		{"name=" + firewallRule, "dir=in", "action=allow", "protocol=UDP", "profile=any",
			fmt.Sprintf("localport=%d", port), "program=" + exe},
	}
	for _, r := range rules {
		args := append([]string{"advfirewall", "firewall", "add", "rule"}, r...)
		if out, err := hidden(exec.Command("netsh", args...)).CombinedOutput(); err != nil {
			fmt.Printf("Warning: firewall rule failed: %s\n", strings.TrimSpace(string(out)))
		}
	}
	return removeFirewall, nil
}

// preferRoute sends dst through this adapter. Windows makes a 255.255.255.255 route for every adapter by
// itself, with a poor metric: adding ours then fails, and a fast network card can win the tie.
func preferRoute(luid winipcfg.LUID, dst netip.Prefix) error {
	err := luid.AddRoute(dst, netip.IPv4Unspecified(), 0)
	if !errors.Is(err, windows.ERROR_OBJECT_ALREADY_EXISTS) {
		return err
	}
	row, err := luid.Route(dst, netip.IPv4Unspecified())
	if err != nil {
		return err
	}
	row.Metric = 0
	return row.Set()
}

func removeFirewall() {
	_ = hidden(exec.Command("netsh", "advfirewall", "firewall", "delete", "rule", "name="+firewallRule)).Run()
}

// hidden runs a console tool without a console window: netd has no console of its own, so Windows would
// otherwise open a new one that flashes on the desktop.
func hidden(cmd *exec.Cmd) *exec.Cmd {
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true, CreationFlags: windows.CREATE_NO_WINDOW}
	return cmd
}
