package main

// "serve": the long-running mode Sharever Connect starts in the background.
// No codes, no console questions: Connect drives everything through the local API.

import (
	"flag"
	"fmt"
	"net"
	"net/http"
	"net/netip"
	"os"
	"os/signal"
	"path/filepath"
	"syscall"
	"time"
)

func cmdServe(args []string) int {
	fs := flag.NewFlagSet("serve", flag.ExitOnError)
	name := fs.String("name", "", "display name")
	port := fs.Int("port", 51888, "UDP port for the tunnel")
	defaultRelay := "178.104.159.96:3478"
	if v, ok := os.LookupEnv("SHAREVER_NETWORK_RELAY"); ok {
		defaultRelay = v
	}
	relayFlag := fs.String("relay", defaultRelay, "Sharever Relay address host:port; empty to disable")
	forceRelay := fs.Bool("force-relay", false, "test option: always use the relay")
	reserve := fs.String("reserve-ports", "", "UDP ports a game server on this PC uses, e.g. 7777,7778,27015; guest mirrors move aside")
	listen := fs.String("api", apiAddress, "local API address (keep it on 127.0.0.1)")
	transferRoot := fs.String("transfer-root", "", "the only folder files may be offered from or saved into (absolute)")
	_ = fs.Parse(args)
	if *transferRoot != "" && !filepath.IsAbs(*transferRoot) {
		fmt.Fprintln(os.Stderr, "Error: --transfer-root must be an absolute path")
		return 2
	}
	if *transferRoot != "" {
		if err := os.MkdirAll(*transferRoot, 0o700); err != nil { // any drive; a missing folder is made
			fmt.Fprintf(os.Stderr, "Error: transfer folder %s: %v\n", *transferRoot, err)
			return 2
		}
	}

	logf := func(format string, a ...any) {
		fmt.Printf("[%s] %s\n", time.Now().Format("15:04:05"), fmt.Sprintf(format, a...))
	}
	priv, myName, err := LoadOrCreateIdentity(*name)
	if err != nil {
		fmt.Fprintln(os.Stderr, "Error:", err)
		return 1
	}
	token, tokenPath, err := loadOrCreateAPIToken()
	if err != nil {
		fmt.Fprintln(os.Stderr, "Error: API token:", err)
		return 1
	}
	var relayAP netip.AddrPort
	if *relayFlag != "" {
		ua, err := net.ResolveUDPAddr("udp4", *relayFlag)
		if err != nil {
			fmt.Fprintln(os.Stderr, "Error: cannot find the relay:", err)
			return 1
		}
		relayAP = netip.AddrPortFrom(ua.AddrPort().Addr().Unmap(), ua.AddrPort().Port())
	}
	var reserved []uint16
	if *reserve != "" {
		if reserved, err = parsePorts(*reserve); err != nil {
			fmt.Fprintln(os.Stderr, "Error: --reserve-ports:", err)
			return 2
		}
	}
	ap, err := netip.ParseAddrPort(*listen)
	if err != nil || !ap.Addr().IsLoopback() {
		fmt.Fprintln(os.Stderr, "Error: --api must be a 127.0.0.1 address")
		return 2
	}
	ln, err := net.Listen("tcp4", *listen)
	if err != nil {
		fmt.Fprintf(os.Stderr, "Error: local API %s is in use (is Sharever Network already running?): %v\n", *listen, err)
		return 1
	}
	e, err := NewEngine(EngineConfig{Name: myName, Port: *port, Relay: relayAP, ForceRelay: *forceRelay, Logf: logf, Reserved: reserved, TransferRoot: *transferRoot}, priv, myName)
	if err != nil {
		fmt.Fprintln(os.Stderr, "Error:", err)
		return 1
	}
	defer e.Close()
	srv := &http.Server{Handler: controlHandler(e, token), ReadHeaderTimeout: 3 * time.Second,
		ReadTimeout: 10 * time.Second, WriteTimeout: 10 * time.Second}
	go srv.Serve(ln)
	defer srv.Close()

	logf("Sharever Network %s serving %q (%s) on API %s, token in %s", version, myName, OverlayAddress(priv.Public()), *listen, tokenPath)
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, os.Interrupt, syscall.SIGTERM)
	<-sig
	logf("Stopping Sharever Network")
	return 0
}
