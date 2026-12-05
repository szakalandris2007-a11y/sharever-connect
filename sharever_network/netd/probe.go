package main

// Test helpers that need no game: "probe" acts like Steam's LAN browser,
// "test-server" answers like an ARK server on the same query port.

import (
	"bytes"
	"flag"
	"fmt"
	"net"
	"os"
	"time"
)

var a2sQuery = append([]byte("\xff\xff\xff\xffTSource Engine Query"), 0)

func cmdProbe(args []string) int {
	fs := flag.NewFlagSet("probe", flag.ExitOnError)
	target := fs.String("to", "255.255.255.255", "broadcast or server address")
	_ = fs.Parse(args)
	sock, err := net.ListenUDP("udp4", nil)
	if err != nil {
		fmt.Fprintln(os.Stderr, "Error:", err)
		return 1
	}
	defer sock.Close()
	fmt.Printf("Looking for game servers like Steam's LAN list does (%s, ports 27015-27020)…\n", *target)
	seen := map[string]bool{}
	for round := 0; round < 4; round++ {
		for port := 27015; port <= 27020; port++ {
			_, _ = sock.WriteToUDP(a2sQuery, &net.UDPAddr{IP: net.ParseIP(*target), Port: port})
		}
		_ = sock.SetReadDeadline(time.Now().Add(time.Second))
		buf := make([]byte, 1400)
		for {
			n, from, err := sock.ReadFromUDP(buf)
			if err != nil {
				break
			}
			if n > 6 && bytes.HasPrefix(buf, []byte("\xff\xff\xff\xffI")) && !seen[from.String()] {
				seen[from.String()] = true
				name, _, _ := bytes.Cut(buf[6:n], []byte{0})
				fmt.Printf("  FOUND %q at %s\n", name, from)
			}
		}
	}
	if len(seen) == 0 {
		fmt.Println("  No server answered.")
		return 1
	}
	return 0
}

func cmdTestServer(args []string) int {
	fs := flag.NewFlagSet("test-server", flag.ExitOnError)
	name := fs.String("name", "Sharever Test World", "server name to show")
	port := fs.Int("port", 27015, "query port")
	_ = fs.Parse(args)
	sock, err := net.ListenUDP("udp4", &net.UDPAddr{Port: *port})
	if err != nil {
		fmt.Fprintf(os.Stderr, "Error: port %d is busy (is ARK already running?): %v\n", *port, err)
		return 1
	}
	fmt.Printf("Test server %q answers LAN queries on UDP %d. Press Ctrl+C to stop.\n", *name, *port)
	reply := []byte("\xff\xff\xff\xffI\x11")
	for _, s := range []string{*name, "TheIsland", "ark_survival_evolved", "ARK: Survival Evolved"} {
		reply = append(append(reply, s...), 0)
	}
	reply = append(reply, 0, 0, 0, 10, 0, 'd', 'w', 0, 1)
	buf := make([]byte, 1400)
	for {
		n, from, err := sock.ReadFromUDP(buf)
		if err != nil {
			return 1
		}
		if bytes.HasPrefix(buf[:n], a2sQuery[:24]) {
			_, _ = sock.WriteToUDP(reply, from)
			fmt.Printf("[%s] answered a LAN query from %s\n", time.Now().Format("15:04:05"), from.IP)
		}
	}
}
