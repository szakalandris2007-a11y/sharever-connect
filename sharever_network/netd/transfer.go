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
	"io/fs"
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
	maxTransferSize   = 64 << 30 // = Connect's world_handoff.MAX_BYTES (snapshots/report's size limit)
	transferIOTimeout = 60 * time.Second
	// A download that gets no byte for this long is given up ("failed"), so it never holds one of the
	// maxFetches slots for good when no member offers the file any more.
	fetchIdleLimit = 10 * time.Minute
	// Finished downloads are forgotten after this long (their state was read by then).
	fetchKeep = 5 * time.Minute
)

type offer struct {
	world, path string
	to          []string // device ids that may fetch it (Connect's "Send save to…"); empty: every member that may host
	size        int64
	mtime       time.Time
	served      int
	active      int       // sends of it under way now
	lastSent    time.Time // when a byte of it last went out
	added       time.Time
}

// pruneOffersLocked drops offers whose file is gone or changed (Connect deletes older save packages), and
// when still full, the oldest offer of the same world: every new save is offered, and the old ones were
// never withdrawn, so after maxOffers saves crew copies stopped. e.mu must be held.
func (e *Engine) pruneOffersLocked(world string) {
	for sha, o := range e.offers {
		st, err := os.Stat(o.path)
		if err != nil || st.Size() != o.size || !st.ModTime().Equal(o.mtime) {
			delete(e.offers, sha)
		}
	}
	if len(e.offers) < maxOffers {
		return
	}
	oldest := ""
	for sha, o := range e.offers {
		if o.world == world && (oldest == "" || o.added.Before(e.offers[oldest].added)) {
			oldest = sha
		}
	}
	if oldest != "" {
		delete(e.offers, oldest)
	}
}

func (e *Engine) fetchIdle() time.Duration {
	if e.idleTest > 0 {
		return e.idleTest
	}
	return fetchIdleLimit
}

// pruneFetchesLocked forgets downloads that finished more than fetchKeep ago. e.mu must be held.
func (e *Engine) pruneFetchesLocked(now time.Time) {
	for sha, j := range e.fetches {
		j.mu.Lock()
		old := !j.finished.IsZero() && now.Sub(j.finished) > fetchKeep
		j.mu.Unlock()
		if old {
			delete(e.fetches, sha)
		}
	}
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
		return "", 0, time.Time{}, fmt.Errorf("%w: file larger than 64 GB", errTransfer)
	}
	h := sha256.New()
	if _, err := io.Copy(h, f); err != nil {
		return "", 0, time.Time{}, err
	}
	return hex.EncodeToString(h.Sum(nil)), st.Size(), st.ModTime(), nil
}

// confine refuses a path outside cfg.TransferRoot, and any link or junction between the root and the path:
// a program that got hold of the API token can't offer this PC's other files or write anywhere else.
func (e *Engine) confine(path string) error {
	root := e.cfg.TransferRoot
	if root == "" {
		return nil
	}
	root, path = longPath(root), longPath(path) // an 8.3 short form and the long form are one folder
	rel, err := filepath.Rel(root, path)
	if err != nil || rel == "." || rel == ".." || strings.HasPrefix(rel, ".."+string(filepath.Separator)) ||
		filepath.IsAbs(rel) || filepath.VolumeName(rel) != "" {
		return fmt.Errorf("%w: only files in Connect's transfer folder", errTransfer)
	}
	at := root
	for _, part := range strings.Split(rel, string(filepath.Separator)) {
		at = filepath.Join(at, part)
		info, err := os.Lstat(at)
		if errors.Is(err, fs.ErrNotExist) {
			return nil // nothing below a missing folder can be a link yet
		}
		if err != nil {
			return err
		}
		if info.Mode()&(fs.ModeSymlink|fs.ModeIrregular) != 0 {
			return fmt.Errorf("%w: links aren't followed in the transfer folder", errTransfer)
		}
	}
	return nil
}

// Offer makes a file available to the members of a world. Returns its sha256 and size.
func (e *Engine) Offer(world, path string) (string, int64, error) {
	return e.OfferTo(world, path, nil)
}

// OfferTo makes a file available only to the members with these device ids (all members that may host
// the world when to is empty). Offering the same file again replaces the list.
func (e *Engine) OfferTo(world, path string, to []string) (string, int64, error) {
	if !filepath.IsAbs(path) {
		return "", 0, fmt.Errorf("%w: path must be absolute", errTransfer)
	}
	e.mu.Lock()
	_, inWorld := e.sessions[world]
	e.mu.Unlock()
	if !inWorld {
		return "", 0, fmt.Errorf("%w: no session for this world", errTransfer)
	}
	if err := e.confine(path); err != nil {
		return "", 0, err
	}
	sha, size, mtime, err := hashFile(path)
	if err != nil {
		return "", 0, err
	}
	e.mu.Lock()
	defer e.mu.Unlock()
	if _, ok := e.offers[sha]; !ok && len(e.offers) >= maxOffers {
		e.pruneOffersLocked(world)
	}
	if _, ok := e.offers[sha]; !ok && len(e.offers) >= maxOffers {
		return "", 0, fmt.Errorf("%w: at most %d files offered at once", errTransfer, maxOffers)
	}
	if o := e.offers[sha]; o != nil && o.world == world && o.path == path && o.size == size && o.mtime.Equal(mtime) {
		o.to = append([]string(nil), to...) // the same file to other PCs: sends under way go on
		return sha, size, nil
	}
	e.offers[sha] = &offer{world: world, path: path, to: append([]string(nil), to...), size: size, mtime: mtime,
		added: time.Now()}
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
	if err := e.confine(dest); err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(dest), 0o700); err != nil {
		return err
	}
	if err := e.confine(dest); err != nil { // again, now that the folders exist: none of them may be a link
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
	e.pruneFetchesLocked(time.Now())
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

// Probe asks the connected members of ``world`` whether one of them offers ``sha`` to this PC, without
// moving any of the file: the request names an offset past every file, which a sender answers with
// "bad_offset" only after it found the offer and allowed this PC to have it. Returns that member's device
// id, or "" when none does (yet). Senders that only know the older protocol answer the same way.
func (e *Engine) Probe(ctx context.Context, world, sha string, request bool) (string, error) {
	sha = strings.ToLower(sha)
	if b, err := hex.DecodeString(sha); err != nil || len(b) != 32 {
		return "", fmt.Errorf("%w: sha256 must be 64 hex characters", errTransfer)
	}
	type target struct {
		addr   netip.Addr
		device string
	}
	var targets []target
	e.mu.Lock()
	if _, ok := e.sessions[world]; !ok {
		e.mu.Unlock()
		return "", fmt.Errorf("%w: no session for this world", errTransfer)
	}
	for _, m := range e.members {
		if m.connected && containsStr(m.worlds, world) {
			targets = append(targets, target{m.addr, m.spec.DeviceID})
		}
	}
	e.mu.Unlock()
	for _, t := range targets {
		if ctx.Err() != nil {
			return "", ctx.Err()
		}
		dctx, cancel := context.WithTimeout(ctx, 5*time.Second)
		c, err := e.tnet.DialContextTCPAddrPort(dctx, netip.AddrPortFrom(t.addr, transferPort))
		cancel()
		if err != nil {
			continue
		}
		_ = c.SetDeadline(time.Now().Add(10 * time.Second))
		off := probeOffset
		if request {
			off = requestOffset
		}
		_, err = fmt.Fprintf(c, "SHF1 %s %d\n", sha, off)
		line := ""
		if err == nil {
			line, _ = bufio.NewReader(c).ReadString('\n')
		}
		c.Close()
		if strings.TrimSpace(line) == "ERR bad_offset" {
			return t.device, nil
		}
	}
	return "", nil
}

// Offsets past every file: a sender answers both with "bad_offset" when it offers the file to the asker,
// and moves none of it. probeOffset only asks; requestOffset also asks the sender to send it (Start pressed
// on the asking PC): a sender that doesn't offer it yet notes the request for Connect (Status.Requests).
const (
	probeOffset   = int64(maxTransferSize) + 1
	requestOffset = int64(maxTransferSize) + 2
	requestKeep   = 2 * time.Minute
)

type saveRequest struct {
	sha, device string
	worlds      []string
	at          time.Time
}

// SaveRequest is a member's request for a file this PC doesn't offer to it (yet).
type SaveRequest struct {
	SHA256   string   `json:"sha256"`
	DeviceID string   `json:"deviceId"`
	Worlds   []string `json:"worlds"`
	AgeSec   int64    `json:"ageSec"`
}

// requestStatus lists the requests of the last requestKeep. e.mu must be held (Status holds it).
func (e *Engine) requestStatus() []SaveRequest {
	out := []SaveRequest{}
	for key, r := range e.requests {
		if time.Since(r.at) > requestKeep {
			delete(e.requests, key)
			continue
		}
		out = append(out, SaveRequest{r.sha, r.device, append([]string(nil), r.worlds...), int64(time.Since(r.at).Seconds())})
	}
	sort.Slice(out, func(i, j int) bool { return out[i].SHA256+out[i].DeviceID < out[j].SHA256+out[j].DeviceID })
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
	lastBytes, lastMove := int64(-1), time.Now()
	for attempt := 0; ; attempt++ {
		j.mu.Lock()
		got := j.bytes
		j.mu.Unlock()
		if got != lastBytes {
			lastBytes, lastMove = got, time.Now()
		} else if time.Since(lastMove) > e.fetchIdle() {
			j.set("failed", "no member sent any of the file for a while; ask again later")
			return
		}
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
	e.cfg.Logf("Received a world save (%s)", human(uint64(j.size)))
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

// mayFetch: an offered save goes only to a PC sharever.app lists as able to host its world, never to a friend
// who only plays there (they could otherwise read its sha256 from world_snapshots and download the save).
// Without the information (an older sharever.app) every member of the world may fetch, as before.
func mayFetch(m *member, world string) bool {
	return mayHostIn(world, m.mayHost, m.strict)
}

// mayHostIn: sharever.app's word for “world“; without one, refused once the site always gives it (strict).
func mayHostIn(world string, mayHost map[string]*bool, strict map[string]bool) bool {
	if may := mayHost[world]; may != nil {
		return *may
	}
	return !strict[world]
}

// mayHostAll: the member may host every world it shares with this PC.
func mayHostAll(worlds []string, mayHost map[string]*bool, strict map[string]bool) bool {
	for _, w := range worlds {
		if !mayHostIn(w, mayHost, strict) {
			return false
		}
	}
	return len(worlds) > 0
}

// noteRequest keeps a member's request for a file, when exactly one member is at that address and it may host
// one of its worlds: Connect decides whether to send it (the file must be its newest save of that world).
func (e *Engine) noteRequest(sha string, addr netip.Addr) {
	e.mu.Lock()
	defer e.mu.Unlock()
	var found *member
	for _, m := range e.members {
		if m.addr != addr {
			continue
		}
		if found != nil {
			return
		}
		found = m
	}
	if found == nil || found.spec.DeviceID == "" {
		return
	}
	var worlds []string
	for _, w := range found.worlds {
		if mayFetch(found, w) {
			worlds = append(worlds, w)
		}
	}
	if len(worlds) == 0 || len(e.requests) >= 64 {
		return
	}
	e.requests[sha+" "+found.spec.DeviceID] = saveRequest{sha, found.spec.DeviceID, worlds, time.Now()}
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
		// Every member at the caller's address must be in the world and allowed: never "any of them".
		for _, m := range e.members {
			if m.addr != ra.Addr().Unmap() {
				continue
			}
			if !containsStr(m.worlds, o.world) || !mayFetch(m, o.world) ||
				len(o.to) > 0 && !containsStr(o.to, m.spec.DeviceID) {
				allowed, member = false, nil
				break
			}
			allowed, member = true, m
		}
	}
	var path string
	var size int64
	var mtime time.Time
	if o != nil {
		path, size, mtime = o.path, o.size, o.mtime
	}
	e.mu.Unlock()
	if off == requestOffset && (o == nil || !allowed) {
		e.noteRequest(sha, ra.Addr().Unmap())
	}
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
	e.mu.Lock()
	if o := e.offers[sha]; o != nil {
		o.active++
		o.lastSent = time.Now()
	}
	e.mu.Unlock()
	defer func() {
		e.mu.Lock()
		if o := e.offers[sha]; o != nil && o.active > 0 {
			o.active--
			o.lastSent = time.Now()
		}
		e.mu.Unlock()
	}()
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
		state := "offered"
		if o.active > 0 {
			state = "sending" // a member fetches it now
		}
		out = append(out, TransferStatus{SHA256: sha, WorldID: o.world, Direction: "send", Path: o.path,
			Size: o.size, Bytes: o.size, State: state, Served: o.served})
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
