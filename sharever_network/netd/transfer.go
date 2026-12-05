package main

// File transfer between members, inside the tunnel. Used for world snapshots in
// a host handover: the old host offers the snapshot archive, the new host fetches
// it. The snapshot's sha256 (from sharever.app's handover record) is the transfer
// id, so no extra signalling is needed.
//
// Wire (TCP over the netstack, port 47780 on the overlay address):
//
//	client: "SHF1 <sha256 hex> <offset>\n"
//	server: "OK <size>\n" + bytes from offset   |   "ERR <code>\n"
//
// Only members that share the offer's world (per the current sessions) are served.
// The receiver writes <dest>.part, resumes after any break, verifies sha256 and
// only then renames it to <dest>.

import (
	"bufio"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"net"
	"net/netip"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

const (
	transferPort      = 47780
	maxOffers         = 8
	maxFetches        = 4
	maxTransferSize   = 8 << 30
	transferIOTimeout = 60 * time.Second
)

type offer struct {
	world, path string
	size        int64
	mtime       time.Time
	served      int
}

type fetchJob struct {
	world, from, sha, dest string
	size                   int64
	mu                     sync.Mutex
	bytes                  int64
	state, err             string // running | waiting | verifying | done | failed | cancelled
	cancel                 context.CancelFunc
	started, finished      time.Time
}

type TransferStatus struct {
	SHA256    string `json:"sha256"`
	WorldID   string `json:"worldId"`
	Direction string `json:"direction"` // "send" | "receive"
	Path      string `json:"path"`
	Size      int64  `json:"size"`
	Bytes     int64  `json:"bytes"`
	State     string `json:"state"`
	Error     string `json:"error,omitempty"`
	Peer      string `json:"peer,omitempty"`
	Served    int    `json:"timesServed,omitempty"`
}

var errTransfer = errors.New("transfer")

func hashFile(path string) (string, int64, time.Time, error) {
	f, err := os.Open(path)
	if err != nil {
		return "", 0, time.Time{}, err
	}
	defer f.Close()
	st, err := f.Stat()
	if err != nil || !st.Mode().IsRegular() {
		return "", 0, time.Time{}, fmt.Errorf("%w: not a regular file", errTransfer)
	}
	if st.Size() > maxTransferSize {
		return "", 0, time.Time{}, fmt.Errorf("%w: file larger than 8 GB", errTransfer)
	}
	h := sha256.New()
	if _, err := io.Copy(h, f); err != nil {
		return "", 0, time.Time{}, err
	}
	return hex.EncodeToString(h.Sum(nil)), st.Size(), st.ModTime(), nil
}

// Offer makes a file available to the members of a world. Returns its sha256 and size.
func (e *Engine) Offer(world, path string) (string, int64, error) {
	if !filepath.IsAbs(path) {
		return "", 0, fmt.Errorf("%w: path must be absolute", errTransfer)
	}
	e.mu.Lock()
	_, inWorld := e.sessions[world]
	e.mu.Unlock()
	if !inWorld {
		return "", 0, fmt.Errorf("%w: no session for this world", errTransfer)
	}
	sha, size, mtime, err := hashFile(path)
	if err != nil {
		return "", 0, err
	}
	e.mu.Lock()
	defer e.mu.Unlock()
	if _, ok := e.offers[sha]; !ok && len(e.offers) >= maxOffers {
		return "", 0, fmt.Errorf("%w: at most %d files offered at once", errTransfer, maxOffers)
	}
	e.offers[sha] = &offer{world: world, path: path, size: size, mtime: mtime}
	return sha, size, nil
}

// Fetch downloads a file a member offered. from is the member's deviceId or public key.
func (e *Engine) Fetch(world, from, sha string, size int64, dest string) error {
	sha = strings.ToLower(sha)
	if b, err := hex.DecodeString(sha); err != nil || len(b) != 32 {
		return fmt.Errorf("%w: sha256 must be 64 hex characters", errTransfer)
	}
	if size <= 0 || size > maxTransferSize {
		return fmt.Errorf("%w: bad size", errTransfer)
	}
	if !filepath.IsAbs(dest) {
		return fmt.Errorf("%w: destPath must be absolute", errTransfer)
	}
	if err := os.MkdirAll(filepath.Dir(dest), 0o700); err != nil {
		return err
	}
	e.mu.Lock()
	defer e.mu.Unlock()
	if _, ok := e.sessions[world]; !ok {
		return fmt.Errorf("%w: no session for this world", errTransfer)
	}
	if j := e.fetches[sha]; j != nil {
		j.mu.Lock()
		active := j.state == "running" || j.state == "waiting" || j.state == "verifying"
		j.mu.Unlock()
		if active {
			return nil // already on its way
		}
	}
	active := 0
	for _, j := range e.fetches {
		j.mu.Lock()
		if j.state == "running" || j.state == "waiting" || j.state == "verifying" {
			active++
		}
		j.mu.Unlock()
	}
	if active >= maxFetches {
		return fmt.Errorf("%w: at most %d downloads at once", errTransfer, maxFetches)
	}
	ctx, cancel := context.WithCancel(context.Background())
	j := &fetchJob{world: world, from: from, sha: sha, dest: dest, size: size, state: "waiting", cancel: cancel, started: time.Now()}
	e.fetches[sha] = j
	go e.runFetch(ctx, j)
	return nil
}

// CancelTransfer withdraws an offer and/or stops a download (its .part file stays for a later resume).
func (e *Engine) CancelTransfer(sha string) bool {
	sha = strings.ToLower(sha)
	e.mu.Lock()
	defer e.mu.Unlock()
	found := false
	if _, ok := e.offers[sha]; ok {
		delete(e.offers, sha)
		found = true
	}
	if j := e.fetches[sha]; j != nil {
		j.cancel()
		found = true
	}
	return found
}

func (j *fetchJob) set(state, err string) {
	j.mu.Lock()
	j.state, j.err = state, err
	if state == "done" || state == "failed" || state == "cancelled" {
		j.finished = time.Now()
	}
	j.mu.Unlock()
}

// peerAddrs finds members of the world by device id or public key; "*" = every connected member
// (content-addressed: any member that offers this sha256 can serve it, e.g. a crew replica holder).
func (e *Engine) peerAddrs(world, from string) []netip.Addr {
	e.mu.Lock()
	defer e.mu.Unlock()
	var out []netip.Addr
	for _, m := range e.members {
		if !containsStr(m.worlds, world) {
			continue
		}
		if from == "*" && m.connected || m.spec.DeviceID == from || m.key.String() == from {
			out = append(out, m.addr)
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Less(out[j]) })
	return out
}

func containsStr(list []string, s string) bool {
	for _, x := range list {
		if x == s {
			return true
		}
	}
	return false
}

func (e *Engine) runFetch(ctx context.Context, j *fetchJob) {
	part := j.dest + ".part"
	backoff := time.Second
	for attempt := 0; ; attempt++ {
		if ctx.Err() != nil {
			j.set("cancelled", "")
			return
		}
		done, err := e.fetchOnce(ctx, j, part, attempt)
		if done {
			break
		}
		if ctx.Err() != nil {
			j.set("cancelled", "")
			return
		}
		var fatal *fatalErr
		if errors.As(err, &fatal) {
			j.set("failed", fatal.Error())
			return
		}
		j.set("waiting", err.Error())
		select {
		case <-ctx.Done():
			j.set("cancelled", "")
			return
		case <-time.After(backoff):
		}
		if backoff < 15*time.Second {
			backoff *= 2
		}
	}
	j.set("verifying", "")
	sha, size, _, err := hashFile(part)
	if err != nil || sha != j.sha || size != j.size {
		os.Remove(part) // corrupt: start over next time
		j.set("failed", "checksum mismatch; the partial file was discarded")
		return
	}
	if err := os.Rename(part, j.dest); err != nil {
		j.set("failed", "could not move the file into place: "+err.Error())
		return
	}
	j.set("done", "")
	e.cfg.Logf("Received %s (%s) from %s", filepath.Base(j.dest), human(uint64(j.size)), j.from)
}

type fatalErr struct{ msg string }

func (f *fatalErr) Error() string { return f.msg }

// fetchOnce runs one connection. done = the part file has all bytes.
func (e *Engine) fetchOnce(ctx context.Context, j *fetchJob, part string, attempt int) (bool, error) {
	addrs := e.peerAddrs(j.world, j.from)
	if len(addrs) == 0 {
		return false, errors.New("the sender is not in this world's network yet")
	}
	addr := addrs[attempt%len(addrs)] // "*": try the holders in turn
	f, err := os.OpenFile(part, os.O_CREATE|os.O_WRONLY, 0o600)
	if err != nil {
		return false, &fatalErr{"cannot write " + part + ": " + err.Error()}
	}
	defer f.Close()
	have, err := f.Seek(0, io.SeekEnd)
	if err != nil {
		return false, &fatalErr{err.Error()}
	}
	if have > j.size {
		_ = f.Truncate(0)
		have, _ = f.Seek(0, io.SeekStart)
	}
	j.mu.Lock()
	j.bytes = have
	j.mu.Unlock()
	if have == j.size {
		return true, nil
	}
	dctx, cancel := context.WithTimeout(ctx, 15*time.Second)
	c, err := e.tnet.DialContextTCPAddrPort(dctx, netip.AddrPortFrom(addr, transferPort))
	cancel()
	if err != nil {
		return false, errors.New("the sender is not reachable yet")
	}
	defer c.Close()
	stop := context.AfterFunc(ctx, func() { c.Close() })
	defer stop()
	_ = c.SetDeadline(time.Now().Add(transferIOTimeout))
	if _, err := fmt.Fprintf(c, "SHF1 %s %d\n", j.sha, have); err != nil {
		return false, err
	}
	br := bufio.NewReader(c)
	line, err := br.ReadString('\n')
	if err != nil {
		return false, errors.New("the sender closed the connection")
	}
	line = strings.TrimSpace(line)
	if code, ok := strings.CutPrefix(line, "ERR "); ok {
		if j.from != "*" && (code == "unknown" || code == "changed" || code == "forbidden") {
			return false, &fatalErr{"the sender refused: " + code}
		}
		return false, errors.New("the sender said: " + code)
	}
	sizeStr, ok := strings.CutPrefix(line, "OK ")
	n, perr := strconv.ParseInt(sizeStr, 10, 64)
	if !ok || perr != nil || n != j.size {
		return false, &fatalErr{"the sender's file has a different size"}
	}
	j.set("running", "")
	buf := make([]byte, 256<<10)
	for have < j.size {
		_ = c.SetDeadline(time.Now().Add(transferIOTimeout))
		want := int64(len(buf))
		if rest := j.size - have; rest < want {
			want = rest
		}
		k, err := br.Read(buf[:want])
		if k > 0 {
			if _, werr := f.Write(buf[:k]); werr != nil {
				return false, &fatalErr{"disk write failed: " + werr.Error()}
			}
			have += int64(k)
			j.mu.Lock()
			j.bytes = have
			j.mu.Unlock()
		}
		if err != nil {
			if have == j.size {
				break
			}
			return false, errors.New("connection lost; resuming")
		}
	}
	return true, f.Sync()
}

// serveTransfers accepts fetches from members on the overlay address.
func (e *Engine) serveTransfers() {
	l, err := e.tnet.ListenTCPAddrPort(netip.AddrPortFrom(e.self, transferPort))
	if err != nil {
		e.cfg.Logf("File transfer unavailable: %v", err)
		return
	}
	go func() {
		<-e.stop
		l.Close()
	}()
	for {
		c, err := l.Accept()
		if err != nil {
			return
		}
		go e.serveOne(c)
	}
}

func (e *Engine) serveOne(c net.Conn) {
	defer c.Close()
	_ = c.SetDeadline(time.Now().Add(transferIOTimeout))
	ra, _ := netip.ParseAddrPort(c.RemoteAddr().String())
	line, err := bufio.NewReader(io.LimitReader(c, 200)).ReadString('\n')
	if err != nil {
		return
	}
	fields := strings.Fields(line)
	if len(fields) != 3 || fields[0] != "SHF1" {
		fmt.Fprint(c, "ERR bad_request\n")
		return
	}
	sha := strings.ToLower(fields[1])
	off, err := strconv.ParseInt(fields[2], 10, 64)
	if err != nil || off < 0 {
		fmt.Fprint(c, "ERR bad_request\n")
		return
	}
	e.mu.Lock()
	o := e.offers[sha]
	allowed, member := false, (*member)(nil)
	if o != nil {
		for _, m := range e.members {
			if m.addr == ra.Addr().Unmap() && containsStr(m.worlds, o.world) {
				allowed, member = true, m
			}
		}
	}
	var path string
	var size int64
	var mtime time.Time
	if o != nil {
		path, size, mtime = o.path, o.size, o.mtime
	}
	e.mu.Unlock()
	switch {
	case o == nil:
		fmt.Fprint(c, "ERR unknown\n")
		return
	case !allowed:
		fmt.Fprint(c, "ERR forbidden\n")
		return
	case off > size:
		fmt.Fprint(c, "ERR bad_offset\n")
		return
	}
	f, err := os.Open(path)
	if err != nil {
		fmt.Fprint(c, "ERR unavailable\n")
		return
	}
	defer f.Close()
	if st, err := f.Stat(); err != nil || st.Size() != size || !st.ModTime().Equal(mtime) {
		fmt.Fprint(c, "ERR changed\n")
		return
	}
	if _, err := f.Seek(off, io.SeekStart); err != nil {
		fmt.Fprint(c, "ERR unavailable\n")
		return
	}
	if _, err := fmt.Fprintf(c, "OK %d\n", size); err != nil {
		return
	}
	viaRelay := func() bool { // live, not the once-a-second copy in member.stats
		ep := readPeerStats(e.dev)[member.key.Hex()].endpoint
		return ep == "" || strings.HasPrefix(ep, relayEndpoint_)
	}
	relay, checked := viaRelay(), time.Now()
	buf := make([]byte, 256<<10)
	for {
		_ = c.SetDeadline(time.Now().Add(transferIOTimeout))
		if time.Since(checked) > 2*time.Second {
			relay, checked = viaRelay(), time.Now()
		}
		chunk := buf
		if relay {
			// The relay drops what exceeds its per-member limit, and TCP over the tunnel
			// recovers slowly from bursts of loss: stay below the limit instead.
			chunk = buf[:relayPaceChunk]
		}
		n, rerr := f.Read(chunk)
		if n > 0 {
			if relay {
				e.relayPace.wait(n, relayTransferRate)
			}
			if _, werr := c.Write(chunk[:n]); werr != nil {
				return
			}
		}
		if rerr != nil {
			break
		}
	}
	e.mu.Lock()
	if o := e.offers[sha]; o != nil {
		o.served++
	}
	e.mu.Unlock()
}

func (e *Engine) transferStatus() []TransferStatus {
	out := []TransferStatus{}
	for sha, o := range e.offers {
		out = append(out, TransferStatus{SHA256: sha, WorldID: o.world, Direction: "send", Path: o.path,
			Size: o.size, Bytes: o.size, State: "offered", Served: o.served})
	}
	for _, j := range e.fetches {
		j.mu.Lock()
		out = append(out, TransferStatus{SHA256: j.sha, WorldID: j.world, Direction: "receive", Path: j.dest,
			Size: j.size, Bytes: j.bytes, State: j.state, Error: j.err, Peer: j.from})
		j.mu.Unlock()
	}
	return out
}

// Relay pacing: the relay forwards 20 Mbit/s per member (rate-mbit); game traffic needs
// the rest, so file transfers over the relay stay at 12 Mbit/s.
const (
	relayTransferRate = 12 * 125000 // bytes per second
	relayPaceChunk    = 16 << 10
)

type pacer struct {
	mu   sync.Mutex
	next time.Time // when the budget is free again
}

// wait blocks until n more bytes fit the rate. Shared by every transfer of the engine.
func (p *pacer) wait(n int, rate float64) {
	p.mu.Lock()
	now := time.Now()
	if p.next.Before(now.Add(-100 * time.Millisecond)) {
		p.next = now.Add(-100 * time.Millisecond) // at most 100 ms of saved-up budget
	}
	p.next = p.next.Add(time.Duration(float64(n) / rate * float64(time.Second)))
	d := time.Until(p.next)
	p.mu.Unlock()
	if d > 0 {
		time.Sleep(d)
	}
}
