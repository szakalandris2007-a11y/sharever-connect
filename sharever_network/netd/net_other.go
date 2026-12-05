//go:build !windows

package main

import (
	"errors"
	"fmt"
	"net/netip"
	"os"
	"os/exec"

	"golang.zx2c4.com/wireguard/tun"
)

// Linux support exists for development and automated tests only.

func requireAdmin() error {
	if os.Geteuid() != 0 {
		return errors.New("run as root")
	}
	return nil
}

func createAdapter() (tun.Device, error) {
	name := os.Getenv("SHAREVER_NETWORK_IFNAME")
	if name == "" {
		name = "sharever0"
	}
	return tun.CreateTUN(name, mtu)
}

func configureAdapter(dev tun.Device, self netip.Addr, overlay netip.Prefix, metric, port int) (func(), error) {
	name, err := dev.Name()
	if err != nil {
		return nil, err
	}
	for _, args := range [][]string{
		{"addr", "add", netip.PrefixFrom(self, overlay.Bits()).String(), "broadcast", directedBroadcast(overlay).String(), "dev", name},
		{"link", "set", name, "up"},
	} {
		if out, err := exec.Command("ip", args...).CombinedOutput(); err != nil {
			return nil, fmt.Errorf("ip %v: %v: %s", args, err, out)
		}
	}
	return func() {}, nil
}
