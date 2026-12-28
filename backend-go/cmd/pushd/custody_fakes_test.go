package main

import (
	"context"
	"errors"
	"io"
	"log/slog"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// Test stand-ins for the C1 window buffer, the C2 token port and the GCS writer. All three
// append to one journal, so a test asserts the order in which a socket's effects happen.

type journal struct {
	mu      sync.Mutex
	entries []string
}

func (j *journal) add(parts ...string) {
	j.mu.Lock()
	defer j.mu.Unlock()
	j.entries = append(j.entries, strings.Join(parts, ":"))
}

func (j *journal) all() []string {
	j.mu.Lock()
	defer j.mu.Unlock()
	return slices.Clone(j.entries)
}

// index is the position of the first entry equal to want, or -1.
func (j *journal) index(want string) int { return slices.Index(j.all(), want) }

func (j *journal) count(prefix string) int {
	n := 0
	for _, e := range j.all() {
		if strings.HasPrefix(e, prefix) {
			n++
		}
	}
	return n
}

// fakeWindows is a minimal C1: one open window per socket, cut on a v2 discontinuity before
// the run and at 60 s of PCM after it. Its buffer is preallocated, as C1's should be.
type fakeWindows struct {
	j          *journal
	sampleRate int
	root       string
	sequence   int64
	open       bool
	win        pushd.Window
}

func newFakeWindows(j *journal) newWindowBuffer {
	return func(sampleRate int, root string, _, _ bool) windowBuffer {
		return &fakeWindows{j: j, sampleRate: sampleRate, root: root}
	}
}

func (f *fakeWindows) limit() int { return f.sampleRate * 2 * 60 }

func (f *fakeWindows) Append(run pushd.CustodyRun) ([]pushd.SealedWindow, error) {
	f.j.add("append", run.ConversationID)
	if len(run.PCM)%2 != 0 {
		return nil, pushd.ErrCustodyWindow
	}
	var closed []pushd.SealedWindow
	if run.Discontinuity {
		if w, ok, err := f.Cut(); err != nil {
			return closed, err
		} else if ok {
			closed = append(closed, w)
		}
	}
	if !f.open {
		f.open = true
		f.win = pushd.Window{
			ConversationID: run.ConversationID, Start: run.Start, SampleRate: f.sampleRate,
			SourceRoot: f.root, FirstSequence: f.sequence, PCM: make([]byte, 0, f.limit()),
		}
	}
	frame, err := pushd.NewCustodyFrame(f.sequence, len(f.win.PCM), run.PCM, run.Start, run.GapBefore)
	if err != nil {
		return closed, err
	}
	f.sequence++
	f.win.Frames = append(f.win.Frames, frame)
	f.win.PCM = append(f.win.PCM, run.PCM...)
	if len(f.win.PCM) >= f.limit() {
		w, _, err := f.Cut()
		if err != nil {
			return closed, err
		}
		closed = append(closed, w)
	}
	return closed, nil
}

// Cut seals the open window with the real pushd.Seal, as C1's buffer does.
func (f *fakeWindows) Cut() (pushd.SealedWindow, bool, error) {
	if !f.open || len(f.win.PCM) == 0 {
		return pushd.SealedWindow{}, false, nil
	}
	w := f.win
	f.open, f.win = false, pushd.Window{}
	sealed, err := pushd.Seal(w)
	return sealed, err == nil, err
}

func (f *fakeWindows) Bytes() int { return len(f.win.PCM) }

// fakeTokens is a C2 stand-in that records every call by exact token. fail makes the next
// n calls of an op fail; lost makes the next n calls apply and then fail, as a committed
// write whose response was lost; block (keyed by op, or op:cid) makes an op wait for its channel, ignoring ctx, the
// way a call that never returns does.
type fakeTokens struct {
	j        *journal
	mu       sync.Mutex
	lease    tokenLease
	late     bool
	seal     sealOutcome
	fail     map[string]int
	retainOp string
	lost     map[string]int
	block    map[string]chan struct{}
	live     map[string]string // cid -> token held on the row
	// abandoned holds tokens stamped by Abandon.
	abandoned map[string]bool
}

func newFakeTokens(j *journal) *fakeTokens {
	return &fakeTokens{
		j: j, fail: map[string]int{}, lost: map[string]int{}, block: map[string]chan struct{}{},
		live: map[string]string{}, abandoned: map[string]bool{},
	}
}

var errFakeToken = errors.New("fake token call failed")

// call journals op, applies it unless it fails, and reports a failure or lost response.
func (f *fakeTokens) call(op, cid, token string, apply func()) error {
	f.mu.Lock()
	gate := f.block[op+":"+cid]
	if gate == nil {
		gate = f.block[op]
	}
	f.mu.Unlock()
	if gate != nil {
		<-gate
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	f.j.add(op, cid, token)
	if cid == "a" && op == f.retainOp {
		return pushdrecord.ErrRetained
	}
	if f.fail[op] > 0 {
		f.fail[op]--
		return errFakeToken
	}
	apply()
	if f.lost[op] > 0 {
		f.lost[op]--
		return errFakeToken
	}
	return nil
}

func (f *fakeTokens) Begin(_ context.Context, _, cid, token string) (bool, bool, error) {
	err := f.call("begin", cid, token, func() { f.live[cid] = token })
	return err == nil, false, err
}

func (f *fakeTokens) Renew(_ context.Context, _, cid, token string) (bool, error) {
	err := f.call("renew", cid, token, func() {})
	return f.late, err
}

func (f *fakeTokens) Clear(_ context.Context, _, cid, token string) error {
	return f.call("clear", cid, token, func() {
		if f.live[cid] == token {
			delete(f.live, cid)
		}
	})
}

func (f *fakeTokens) Seal(_ context.Context, _, cid string) (sealOutcome, pushdrecord.Projection, error) {
	var outcome sealOutcome
	err := f.call("seal", cid, "", func() { outcome = f.seal })
	return outcome, pushdrecord.Projection{}, err
}

func (f *fakeTokens) setSeal(o sealOutcome) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.seal = o
}

func (f *fakeTokens) MarkFailed(_ context.Context, _, cid string) error {
	return f.call("mark_failed", cid, "", func() {})
}

func (f *fakeTokens) Abandon(_ context.Context, _, cid, token string) (bool, error) {
	err := f.call("abandon", cid, token, func() { f.abandoned[token] = true })
	return err == nil, err
}

func (f *fakeTokens) Lease(string) tokenLease {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.lease
}

func (f *fakeTokens) setBlock(op string, gate chan struct{}) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.block[op] = gate
}

func (f *fakeTokens) setFail(op string, n int) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.fail[op] = n
}

func (f *fakeTokens) token(cid string) string {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.live[cid]
}

func (f *fakeTokens) wasAbandoned(token string) bool {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.abandoned[token]
}

// fakeWriter is the GCS writer: each commit takes the next queued error (nil once empty).
// block makes a commit wait for its channel, ignoring ctx, as a storage call that has not
// returned.
type fakeWriter struct {
	j    *journal
	mu   sync.Mutex
	errs []error
	// committed are the custody roots of committed windows, in order.
	committed []string
	block     chan struct{}
	// started is signalled when a commit begins, if set.
	started chan struct{}
}

func (f *fakeWriter) Commit(_ context.Context, _ string, _ bool, sealed pushd.SealedWindow) (pushd.Receipt, error) {
	w := sealed.Window()
	f.mu.Lock()
	gate, started := f.block, f.started
	f.mu.Unlock()
	if started != nil {
		started <- struct{}{}
	}
	if gate != nil {
		<-gate
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	f.j.add("commit", w.ConversationID)
	var err error
	if len(f.errs) > 0 {
		err, f.errs = f.errs[0], f.errs[1:]
	}
	if err != nil {
		return pushd.Receipt{}, err
	}
	f.committed = append(f.committed, w.SourceRoot)
	return pushd.Receipt{
		Bucket: "b", Path: "raw-live/u/" + w.ObjectName(), Generation: "1", ManifestGeneration: "2",
		ConversationID: w.ConversationID, Start: w.Start, Samples: w.Samples(), SampleRate: w.SampleRate,
	}, nil
}

func (f *fakeWriter) roots() []string {
	f.mu.Lock()
	defer f.mu.Unlock()
	return slices.Clone(f.committed)
}

// fakeDebt is the projection debt port: each Mark journals one "mark:<cid>" per cid. fail
// makes the next n Marks fail before writing.
type fakeDebt struct {
	j    *journal
	mu   sync.Mutex
	fail int
	// err, when set, fails every Mark with it.
	err error
}

func (f *fakeDebt) Mark(_ context.Context, _ string, cids []string) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.err != nil {
		return f.err
	}
	if f.fail > 0 {
		f.fail--
		f.j.add("mark_error")
		return errFakeToken
	}
	for _, cid := range cids {
		f.j.add("mark", cid)
	}
	return nil
}

// custodyFixture is one set of custody ports sharing a journal.
type custodyFixture struct {
	j      *journal
	tokens *fakeTokens
	writer *fakeWriter
	debt   *fakeDebt
}

func newCustodyFixture() custodyFixture {
	j := &journal{}
	return custodyFixture{j: j, tokens: newFakeTokens(j), writer: &fakeWriter{j: j}, debt: &fakeDebt{j: j}}
}

func (f custodyFixture) ports() custodyPorts {
	return custodyPorts{writer: f.writer, windows: newFakeWindows(f.j), tokens: f.tokens, debt: f.debt}
}

// session builds a custody session directly, for tests of one socket's state machine.
func (f custodyFixture) session(m *metrics) *custodySession {
	p := f.ports()
	return newCustodySession("u", false, p, p.windows(16000, "root", false, false), m, slog.New(slog.NewTextHandler(io.Discard, nil)))
}

// privateCloudSinks are the harness sinks of an owner with private cloud sync and every
// custody port present.
func privateCloudSinks(f custodyFixture) sinks {
	s := newRecorder(pushd.Settings{PrivateCloudSync: true}).sinks()
	s.custody = f.ports()
	return s
}

// seconds is n seconds of 16 kHz PCM16.
func seconds(n float64) []byte { return make([]byte, int(n*32000)&^1) }

// fakeClock is a settable clock for lease and retry timing.
type fakeClock struct {
	mu  sync.Mutex
	now time.Time
}

func (c *fakeClock) Now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.now
}

func (c *fakeClock) advance(d time.Duration) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.now = c.now.Add(d)
}

func (*fakeTokens) WaitForProjection(context.Context, string, string, float64) (bool, error) {
	return false, nil
}

func (*fakeWindows) Conflicts(pushd.Audio, int) bool { return false }
