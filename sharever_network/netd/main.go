// sharever-netd is the Sharever Network prototype: a private, game-ready virtual LAN
// between crew members, built on WireGuard and the Wintun adapter.
//
//	sharever-netd up [--name NAME] [--port 51888] [--peer CODE ...]
//	sharever-netd id
//
// "up" prints this machine's connection code, asks for the friends' codes,
// creates the "Sharever Network" adapter and keeps the tunnel running until Ctrl+C.
package main

import (
	"bufio"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"net"
	"net/netip"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"

	"golang.zx2c4.com/wireguard/conn"
	"golang.zx2c4.com/wireguard/device"
	"golang.zx2c4.com/wireguard/tun"
	"golang.zx2c4.com/wireguard/tun/netstack"
)

const (
	adapterName = "Sharever Network"
	mtu         = 1380 // leaves room for WireGuard over mobile and PPPoE links
	version     = "0.5.0"
	// apiLevel grows with every change to the local API that Connect relies on: 3 = targeted offers,
	// probe and save requests (final8). The version string stayed 0.4.8 across those builds.
	apiLevel = 3
)

type peerList []string

func (p *peerList) String() string     { return strings.Join(*p, ",") }
func (p *peerList) Set(v string) error { *p = append(*p, v); return nil }

func main() {
	if len(os.Args) < 2 {
		usage()
		os.Exit(2)
	}
	switch os.Args[1] {
	case "up":
		os.Exit(cmdUp(os.Args[2:]))
	case "id":
		os.Exit(cmdID(os.Args[2:]))
	case "serve":
		os.Exit(cmdServe(os.Args[2:]))
	case "probe":
		os.Exit(cmdProbe(os.Args[2:]))
	case "test-server":
		os.Exit(cmdTestServer(os.Args[2:]))
	case "relay-check":
		os.Exit(cmdRelayCheck(os.Args[2:]))
	case "relay":
		os.Exit(cmdRelay(os.Args[2:]))
	case "relay-ticket":
		os.Exit(cmdRelayTicket(os.Args[2:]))
	case "version", "--version":
		fmt.Println("sharever-netd", version)
	default:
		usage()
		os.Exit(2)
	}
}

func usage() {
	fmt.Fprintln(os.Stderr, `Sharever Network prototype `+version+`

Usage:
  sharever-netd up [--name NAME] [--port 51888] [--peer CODE]...
  sharever-netd id
  sharever-netd serve [--name NAME]         background mode for Sharever Connect (local API, no administrator)
  sharever-netd test-server [--name NAME]   answer LAN queries like an ARK server
  sharever-netd probe [--to ADDRESS]        list servers like Steam's LAN browser
  sharever-netd relay [--listen :3478]      run the Sharever Relay (server side)

"up" must run as administrator on Windows.`)
}

func cmdID(args []string) int {
	fs := flag.NewFlagSet("id", flag.ExitOnError)
	name := fs.String("name", "", "display name")
	_ = fs.Parse(args)
	priv, n, err := LoadOrCreateIdentity(*name)
	if err != nil {
		fmt.Fprintln(os.Stderr, "Error:", err)
		return 1
	}
	pub := priv.Public()
	fmt.Printf("Name:            %s\nPublic key:      %s\nNetwork address: %s\n", n, pub, OverlayAddress(pub))
	return 0
}

type remote struct {
	name      string
	key       Key
	addr      netip.Addr
	endpoints []string
	next      int
	tried     time.Time
	connected bool
}

func cmdUp(args []string) int {
	fs := flag.NewFlagSet("up", flag.ExitOnError)
	name := fs.String("name", "", "display name shown to friends")
	port := fs.Int("port", 51888, "UDP port for the tunnel")
	mode := fs.String("mode", "lan", "lan = virtual adapter (Wintun, needs administrator); mirror = driverless, no administrator")
	share := fs.String("share", "", "mirror mode, host PC: UDP ports of the local world to share, e.g. 7777,7778,27015")
	mirrorFrom := fs.String("mirror", "", "mirror mode, friend PC: network address of the host, e.g. 10.77.12.34")
	mirrorPorts := fs.String("ports", "7777,7778,27015", "mirror mode, friend PC: UDP ports to mirror; local=host pairs if a port is taken, e.g. 17777=7777,17778=7778,27016=27015")
	tag := fs.String("tag", " [Sharever]", "mirror mode: text added to the world's name in the LAN list")
	metric := fs.Int("metric", 5, "adapter route metric; low values let LAN discovery use Sharever Network")
	noStun := fs.Bool("no-stun", false, "do not ask public STUN servers for the internet address")
	public := fs.String("public", os.Getenv("SHAREVER_NETWORK_EXTRA_ENDPOINT"), "extra internet address:port to advertise (e.g. a router port forward)")
	defaultRelay := "178.104.159.96:3478" // Sharever Relay 1 (Hetzner, Nuremberg); becomes relay.sharever.app
	if v, ok := os.LookupEnv("SHAREVER_NETWORK_RELAY"); ok {
		defaultRelay = v
	}
	relayFlag := fs.String("relay", defaultRelay, "Sharever Relay address host:port (fallback path and STUN); empty to disable")
	ticketFile := fs.String("ticket-file", "", "file with relay tickets, one per line")
	forceRelay := fs.Bool("force-relay", false, "test option: never try direct links, always use the relay")
	report := fs.Bool("report", false, "for a program that runs this one: also print JSON lines that start with @@, and stop when stdin closes")
	var peers peerList
	fs.Var(&peers, "peer", "friend's connection code (repeatable)")
	_ = fs.Parse(args)

	driverless := *mode == "mirror"
	if !driverless && *mode != "lan" {
		fmt.Fprintln(os.Stderr, "Error: --mode is lan or mirror")
		return 2
	}
	if !driverless {
		if err := requireAdmin(); err != nil {
			fmt.Fprintln(os.Stderr, "Error:", err)
			return 1
		}
	}
	var tickets []string
	if *ticketFile != "" {
		b, err := os.ReadFile(*ticketFile)
		if err != nil {
			fmt.Fprintln(os.Stderr, "Error: cannot read the relay tickets:", err)
			return 1
		}
		tickets = strings.Fields(string(b))
	}
	priv, myName, err := LoadOrCreateIdentity(*name)
	if err != nil {
		fmt.Fprintln(os.Stderr, "Error:", err)
		return 1
	}
	pub := priv.Public()
	self := OverlayAddress(pub)

	var relayAP netip.AddrPort
	if *relayFlag != "" {
		ua, err := net.ResolveUDPAddr("udp4", *relayFlag)
		if err != nil {
			fmt.Fprintln(os.Stderr, "Error: cannot find the relay:", err)
			return 1
		}
		relayAP = ua.AddrPort()
		relayAP = netip.AddrPortFrom(relayAP.Addr().Unmap(), relayAP.Port())
		stunServers = append([]string{relayAP.String()}, stunServers...)
	}

	// Hold the tunnel port while codes are exchanged so the router keeps our public mapping alive.
	sock, err := net.ListenUDP("udp4", &net.UDPAddr{Port: *port})
	if err != nil {
		fmt.Fprintf(os.Stderr, "Error: UDP port %d is in use (%v). Try --port with another number.\n", *port, err)
		return 1
	}
	endpoints := localEndpoints(*port)
	if *public != "" {
		if ap, err := netip.ParseAddrPort(*public); err == nil {
			endpoints = append(endpoints, ap.String())
		} else {
			fmt.Fprintln(os.Stderr, "Ignored --public: use the form 84.1.2.3:51888")
		}
	}
	if !*noStun {
		if pubEP, err := stunDiscover(sock); err == nil {
			if pubEP.Port() != uint16(*port) {
				fmt.Printf("Note: the router changed the port to %d. Direct internet links may need the relay later.\n", pubEP.Port())
			}
			endpoints = append(endpoints, pubEP.String())
			if easy, known := natIsEasy(sock, pubEP); known && easy {
				fmt.Println("Router check: friendly. Direct internet links should work.")
			} else if known {
				fmt.Println("Router check: strict (the port changes per destination). Internet links will need the Sharever Relay.")
			}
		} else {
			fmt.Println("Note: could not learn the internet address:", err)
		}
	}
	code := Invite{Version: 1, Name: myName, PublicKey: pub.String(), Endpoints: endpoints}.Encode()

	fmt.Printf("\nSharever Network %s\nYou are %q, network address %s\n\n", version, myName, self)
	fmt.Println("Send this code to your friend:")
	fmt.Println()
	fmt.Println(code)
	fmt.Println()
	say := func(what string, value any) {
		if b, err := json.Marshal(map[string]any{what: value}); *report && err == nil {
			fmt.Printf("@@%s\n", b)
		}
	}
	say("code", code)

	stopKeepalive := make(chan struct{})
	go stunKeepalive(sock, *noStun, stopKeepalive)
	if len(peers) == 0 {
		peers = readCodes()
	}
	close(stopKeepalive)

	var remotes []*remote
	for _, c := range peers {
		inv, key, err := DecodeInvite(c)
		if err != nil {
			fmt.Fprintln(os.Stderr, "Skipped a code:", err)
			continue
		}
		if key == pub {
			fmt.Fprintln(os.Stderr, "Skipped your own code.")
			continue
		}
		eps := inv.Endpoints
		if *forceRelay {
			eps = nil
		}
		if relayAP.IsValid() {
			eps = append(eps, relayEndpoint_+RelayIDOf(key).String()) // last resort, always works
		}
		remotes = append(remotes, &remote{name: inv.Name, key: key, addr: OverlayAddress(key), endpoints: eps})
	}
	if len(remotes) == 0 {
		fmt.Fprintln(os.Stderr, "Error: no valid friend code was given.")
		return 1
	}
	sock.Close()

	var tunDev tun.Device
	var fan *FanoutTUN
	var tnet *netstack.Net
	if driverless {
		tunDev, tnet, err = netstack.CreateNetTUN([]netip.Addr{self}, nil, mtu)
		if err != nil {
			fmt.Fprintln(os.Stderr, "Error: could not start the network:", err)
			return 1
		}
		if err := tuneTunnelTCP(tnet); err != nil {
			fmt.Fprintln(os.Stderr, "Warning:", err)
		}
	} else {
		inner, err := createAdapter()
		if err != nil {
			fmt.Fprintln(os.Stderr, "Error: could not create the network adapter:", err)
			return 1
		}
		fan = NewFanoutTUN(inner, self, Overlay)
		tunDev = fan
	}
	logger := device.NewLogger(device.LogLevelError, "wireguard: ")
	heard := &heardBind{Bind: conn.NewDefaultBind()}
	bind := NewRelayBind(heard, relayAP, pub)
	bind.SetTickets(tickets)
	dev := device.NewDevice(tunDev, bind, logger)
	defer dev.Close()

	var cfg strings.Builder
	fmt.Fprintf(&cfg, "private_key=%s\nlisten_port=%d\nreplace_peers=true\n", priv.Hex(), *port)
	var addrs []netip.Addr
	for _, r := range remotes {
		fmt.Fprintf(&cfg, "public_key=%s\npersistent_keepalive_interval=20\nallowed_ip=%s/32\n", r.key.Hex(), r.addr)
		if len(r.endpoints) > 0 {
			fmt.Fprintf(&cfg, "endpoint=%s\n", r.endpoints[0])
			r.tried = time.Now()
		}
		addrs = append(addrs, r.addr)
	}
	if err := dev.IpcSet(cfg.String()); err != nil {
		fmt.Fprintln(os.Stderr, "Error: tunnel configuration failed:", err)
		return 1
	}
	if fan != nil {
		fan.SetPeers(addrs)
	}
	if err := dev.Up(); err != nil {
		fmt.Fprintln(os.Stderr, "Error: tunnel start failed:", err)
		return 1
	}
	mirrorStats := &MirrorStats{}
	if driverless {
		if *share != "" {
			ports, err := parsePorts(*share)
			if err == nil {
				invited := map[netip.Addr]bool{}
				for _, r := range remotes {
					invited[r.addr] = true
				}
				_, err = startHostShare(tnet, self, ports, mirrorStats, func(a netip.Addr) bool { return invited[a] })
			}
			if err != nil {
				fmt.Fprintln(os.Stderr, "Error:", err)
				return 1
			}
			fmt.Printf("Sharing the world on this PC (UDP %s) with your friends.\n", *share)
		}
		if *mirrorFrom != "" {
			host, err := netip.ParseAddr(*mirrorFrom)
			ports, perr := parsePortMaps(*mirrorPorts)
			if err != nil || !Overlay.Contains(host) {
				fmt.Fprintln(os.Stderr, "Error: --mirror needs the host's network address (10.77.x.y)")
				return 1
			}
			if perr != nil {
				fmt.Fprintln(os.Stderr, "Error:", perr)
				return 1
			}
			if _, err := startMirror(tnet, host, ports, *tag, mirrorStats); err != nil {
				fmt.Fprintln(os.Stderr, "Error:", err)
				return 1
			}
			fmt.Printf("The friend's world (%s) now appears in your game's LAN list.\n", host)
		}
	} else {
		cleanup, err := configureAdapter(tunDev.(*FanoutTUN).Device, self, Overlay, *metric, *port)
		if err != nil {
			fmt.Fprintln(os.Stderr, "Error: adapter setup failed:", err)
			return 1
		}
		defer cleanup()
	}

	fmt.Printf("\nSharever Network is on. Your address: %s. Press Ctrl+C to stop.\n", self)
	for _, r := range remotes {
		fmt.Printf("  Friend %q will appear as %s\n", r.name, r.addr)
	}

	board := &statusBoard{}
	board.serve()
	publish := func(stats map[string]peerStats) {
		st := Status{Version: version, API: apiLevel, AdapterUp: !driverless, Adapter: adapterName, Name: myName,
			Address: self.String(), Network: Overlay.String(), Mode: *mode}
		if fan != nil {
			st.Broadcasts = fan.Stats.CopiesSent.Load()
		}
		for _, r := range remotes {
			ps := stats[r.key.Hex()]
			m := MemberStatus{Name: r.name, Address: r.addr.String(), State: "searching", BytesSent: ps.tx, BytesReceived: ps.rx}
			if r.connected {
				m.State, m.Endpoint, m.Path = "connected", ps.endpoint, "direct"
				if strings.HasPrefix(ps.endpoint, relayEndpoint_) {
					m.Path = "relay"
				}
				m.LastHandshake = ps.handshake.UTC().Format(time.RFC3339)
			}
			st.Members = append(st.Members, m)
		}
		board.set(st)
		say("status", st)
	}
	publish(nil)

	sig := make(chan os.Signal, 1)
	signal.Notify(sig, os.Interrupt, syscall.SIGTERM)
	if *report {
		go func() {
			_, _ = io.Copy(io.Discard, os.Stdin)
			sig <- os.Interrupt
		}()
	}
	tick := time.NewTicker(time.Second)
	defer tick.Stop()
	lastReport, started := time.Time{}, time.Now()
	for {
		select {
		case <-sig:
			fmt.Println("\nStopping Sharever Network…")
			return 0
		case <-tick.C:
			stats := readPeerStats(dev)
			for _, r := range remotes {
				s := stats[r.key.Hex()]
				fresh := !s.handshake.IsZero() && time.Since(s.handshake) < 3*time.Minute
				if fresh && !r.connected {
					fmt.Printf("[%s] Connected to %q via %s\n", time.Now().Format("15:04:05"), r.name, describePath(s.endpoint))
				} else if !fresh && r.connected {
					fmt.Printf("[%s] Lost %q, searching again…\n", time.Now().Format("15:04:05"), r.name)
				}
				r.connected = fresh
				// Try the next candidate address until a handshake succeeds.
				if !fresh && len(r.endpoints) > 1 && time.Since(r.tried) > 7*time.Second {
					r.next = (r.next + 1) % len(r.endpoints)
					_ = dev.IpcSet(fmt.Sprintf("public_key=%s\nupdate_only=true\nendpoint=%s\n", r.key.Hex(), r.endpoints[r.next]))
					r.tried = time.Now()
				}
			}
			publish(stats)
			if fan != nil {
				for _, port := range fan.doors.silent() {
					open := tcpListening(self, port)
					fmt.Printf("[%s] "+doorHint(port, open)+"\n", time.Now().Format("15:04:05"), port)
					say("door", map[string]any{"port": port, "listening": open})
				}
			}
			if time.Since(lastReport) >= 15*time.Second {
				lastReport = time.Now()
				if bind.Rejected() {
					fmt.Printf("[%s] The relay refused this PC: it has no valid ticket.\n", time.Now().Format("15:04:05"))
				} else if relayAP.IsValid() && !bind.Registered() {
					fmt.Printf("[%s] Relay %s is not answering; only direct links can work.\n", time.Now().Format("15:04:05"), relayAP)
				}
				for _, r := range remotes {
					s := stats[r.key.Hex()]
					state := "searching"
					if r.connected {
						state = fmt.Sprintf("connected, last handshake %ds ago", int(time.Since(s.handshake).Seconds()))
					}
					fmt.Printf("[%s] %s (%s): %s, sent %s, received %s\n", time.Now().Format("15:04:05"),
						r.name, r.addr, state, human(s.tx), human(s.rx))
					if !r.connected && time.Since(started) > 30*time.Second {
						fmt.Println("           " + searchHint(heard.Handshakes.Load(), s.rx, r.name))
						say("silent", map[string]any{"address": r.addr.String(), "wrongCode": heard.Handshakes.Load() > 0 && s.rx == 0})
					}
				}
				if fan != nil {
					fmt.Printf("           LAN discovery: %d broadcasts seen (%d game queries), %d copies sent, %d packets refused\n",
						fan.Stats.Broadcasts.Load(), fan.Stats.DiscoveryHit.Load(), fan.Stats.CopiesSent.Load(), fan.Stats.Refused.Load())
				} else {
					mirrorStats.mu.Lock()
					fmt.Printf("           Game traffic: %d active players/queries, %d packets carried\n", mirrorStats.Sessions, mirrorStats.Packets)
					mirrorStats.mu.Unlock()
				}
			}
		}
	}
}

func readCodes() []string {
	fmt.Println("Paste your friend's code and press Enter. More friends: one code after the other. An empty line starts.")
	var codes []string
	in := bufio.NewScanner(os.Stdin)
	in.Buffer(make([]byte, 64*1024), 64*1024)
	for {
		fmt.Print("> ")
		if !in.Scan() {
			break
		}
		line := strings.TrimSpace(in.Text())
		if line == "" {
			if len(codes) > 0 {
				break
			}
			continue
		}
		if _, _, err := DecodeInvite(line); err != nil {
			fmt.Println("  ", err)
			continue
		}
		codes = append(codes, line)
		fmt.Println("   Code accepted. Paste another one, or press Enter to start.")
	}
	return codes
}

func stunKeepalive(sock *net.UDPConn, disabled bool, stop <-chan struct{}) {
	if disabled {
		return
	}
	t := time.NewTicker(15 * time.Second)
	defer t.Stop()
	for {
		select {
		case <-stop:
			return
		case <-t.C:
			if addr, err := net.ResolveUDPAddr("udp4", stunServers[0]); err == nil {
				req, _ := stunRequest()
				_, _ = sock.WriteToUDP(req, addr)
			}
		}
	}
}

// localEndpoints lists this machine's private LAN addresses, which work when both PCs share a network.
func localEndpoints(port int) []string {
	var out []string
	ifaces, _ := net.Interfaces()
	for _, ifc := range ifaces {
		if ifc.Flags&net.FlagUp == 0 || ifc.Flags&net.FlagLoopback != 0 {
			continue
		}
		addrs, _ := ifc.Addrs()
		for _, a := range addrs {
			ipn, ok := a.(*net.IPNet)
			if !ok {
				continue
			}
			ip, ok := netip.AddrFromSlice(ipn.IP.To4())
			if !ok || !ip.IsPrivate() || Overlay.Contains(ip) {
				continue
			}
			out = append(out, netip.AddrPortFrom(ip, uint16(port)).String())
		}
	}
	return out
}

type peerStats struct {
	endpoint  string
	handshake time.Time
	rx, tx    uint64
}

func readPeerStats(dev *device.Device) map[string]peerStats {
	out := map[string]peerStats{}
	dump, err := dev.IpcGet()
	if err != nil {
		return out
	}
	var cur string
	var s peerStats
	var sec int64
	flush := func() {
		if cur != "" {
			if sec > 0 {
				s.handshake = time.Unix(sec, 0)
			}
			out[cur] = s
		}
	}
	for _, line := range strings.Split(dump, "\n") {
		k, v, ok := strings.Cut(line, "=")
		if !ok {
			continue
		}
		switch k {
		case "public_key":
			flush()
			cur, s, sec = v, peerStats{}, 0
		case "endpoint":
			s.endpoint = v
		case "last_handshake_time_sec":
			fmt.Sscan(v, &sec)
		case "rx_bytes":
			fmt.Sscan(v, &s.rx)
		case "tx_bytes":
			fmt.Sscan(v, &s.tx)
		}
	}
	flush()
	return out
}

// tcpListening asks from this PC itself, which its firewall lets through.
func tcpListening(self netip.Addr, port uint16) bool {
	c, err := net.DialTimeout("tcp4", netip.AddrPortFrom(self, port).String(), time.Second)
	if err != nil {
		return false
	}
	c.Close()
	return true
}

func describePath(endpoint string) string {
	if strings.HasPrefix(endpoint, relayEndpoint_) {
		return "Sharever Relay"
	}
	return "direct link " + endpoint
}

func human(b uint64) string {
	switch {
	case b >= 1<<20:
		return fmt.Sprintf("%.1f MB", float64(b)/(1<<20))
	case b >= 1<<10:
		return fmt.Sprintf("%.1f KB", float64(b)/(1<<10))
	}
	return fmt.Sprintf("%d B", b)
}

var _ tun.Device = (*FanoutTUN)(nil)
