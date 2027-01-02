package messagingmaint_test

import (
	"cmp"
	"context"
	"errors"
	"slices"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint"
	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// These tests run the handler on real workers against Postgres (queuetest). The store is
// an in-memory stand-in that keeps what a real one keeps: which rows exist, in what
// order, and what a delete of each would answer. The Firestore behaviour itself is tested
// in internal/adapters/messagingstore, on the emulator.

const (
	causeStoreDown     queue.Cause = "store_down"
	causeStoreRejected queue.Cause = "store_rejected"
)

type classified struct{ outcome queue.Outcome }

func (classified) Error() string            { return "classified store failure" }
func (c classified) Outcome() queue.Outcome { return c.outcome }

// row is one stored row: its candidate facts and what Remove answers for it.
type row struct {
	candidate messagingmaint.Candidate
	// answer is what the store's own re-check says; empty means it deletes the row.
	answer messagingmaint.Disposition
}

type memory struct {
	mu   sync.Mutex
	rows []row
	// scans counts first-page reads per pass: one per attempt of that pass. Such a read has
	// no path in its cursor, wherever the attempt starts.
	scans map[messagingmaint.Pass]int
	// removes records the paths Remove was asked for, in order.
	removes []string
	// failures are consumed one per Remove call of the named pass; a nil entry lets that
	// call through.
	failures map[messagingmaint.Pass][]error
	// inside counts callers currently in the store; overlap is its high-water mark.
	inside, overlap atomic.Int32
	// hold, when set, is waited on inside every Candidates call.
	hold chan struct{}
}

func newMemory(rows ...row) *memory {
	return &memory{rows: rows, scans: make(map[messagingmaint.Pass]int), failures: make(map[messagingmaint.Pass][]error)}
}

func (m *memory) enter() func() {
	now := m.inside.Add(1)
	for {
		seen := m.overlap.Load()
		if now <= seen || m.overlap.CompareAndSwap(seen, now) {
			break
		}
	}
	return func() { m.inside.Add(-1) }
}

func (m *memory) Candidates(ctx context.Context, g queue.Guarded, q messagingmaint.Query) ([]messagingmaint.Candidate, error) {
	defer m.enter()()
	if err := g.Err(); err != nil {
		return nil, err
	}
	if m.hold != nil {
		select {
		case <-m.hold:
		case <-ctx.Done():
			return nil, ctx.Err()
		}
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	if q.After.Path == "" {
		m.scans[q.Pass]++
	}
	var page []messagingmaint.Candidate
	for _, r := range m.rows {
		c := r.candidate
		after := c.At.After(q.After.At) || (c.At.Equal(q.After.At) && c.Path > q.After.Path)
		if c.Pass == q.Pass && (q.After == (messagingmaint.Cursor{}) || after) {
			page = append(page, c)
		}
	}
	slices.SortFunc(page, func(a, b messagingmaint.Candidate) int {
		return cmp.Or(a.At.Compare(b.At), cmp.Compare(a.Path, b.Path))
	})
	return page[:min(len(page), q.Limit)], nil
}

func (m *memory) Remove(_ context.Context, g queue.Guarded, c messagingmaint.Candidate, _ messagingmaint.Cut) (messagingmaint.Disposition, error) {
	defer m.enter()()
	if err := g.Err(); err != nil {
		return "", err
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	if pending := m.failures[c.Pass]; len(pending) > 0 {
		m.failures[c.Pass] = pending[1:]
		if pending[0] != nil {
			return "", pending[0]
		}
	}
	m.removes = append(m.removes, c.Path)
	at := slices.IndexFunc(m.rows, func(r row) bool { return r.candidate.Path == c.Path })
	if at < 0 {
		return messagingmaint.Gone, nil
	}
	if answer := m.rows[at].answer; answer != "" {
		return answer, nil
	}
	m.rows = slices.Delete(m.rows, at, at+1)
	return messagingmaint.Removed, nil
}

func (m *memory) paths() []string {
	m.mu.Lock()
	defer m.mu.Unlock()
	var out []string
	for _, r := range m.rows {
		out = append(out, r.candidate.Path)
	}
	slices.Sort(out)
	return out
}

var (
	testNow    = time.Date(2026, 12, 10, 21, 17, 0, 0, time.UTC)
	testCutoff = testNow.Add(-30 * 24 * time.Hour)
)

func proof(path, owner string, age time.Duration) row {
	return row{candidate: messagingmaint.Candidate{Pass: messagingmaint.PassProofs, Path: "channel_link_proofs/" + path, At: testNow.Add(-age), Owner: owner}}
}

func identity(path string, pastCutoff time.Duration) row {
	return row{candidate: messagingmaint.Candidate{Pass: messagingmaint.PassIdentities, Path: "channel_identities/" + path, At: testCutoff.Add(-pastCutoff)}}
}

func inbox(path string, pastCutoff time.Duration) row {
	return row{candidate: messagingmaint.Candidate{Pass: messagingmaint.PassInbox, Path: path, At: testCutoff.Add(-pastCutoff), Status: "done"}}
}

func waitlist(owner string, age time.Duration) row {
	return row{candidate: messagingmaint.Candidate{Pass: messagingmaint.PassWaitlist, Path: "users/" + owner + "/channel_waitlist/imessage", At: testNow.Add(-age)}}
}

func (r row) answering(d messagingmaint.Disposition) row { r.answer = d; return r }

type bench struct {
	*queuetest.Harness
	service *messagingmaint.Service
	store   *memory
}

func open(t *testing.T, store *memory, limit, examine int) bench {
	t.Helper()
	h := queuetest.Open(t, queuetest.Policy(), messagingmaint.Declaration(causeStoreDown, causeStoreRejected))
	retention, err := rules.NewRetention(30)
	if err != nil {
		t.Fatal(err)
	}
	budget, err := rules.NewBudget(limit, examine)
	if err != nil {
		t.Fatal(err)
	}
	service, err := messagingmaint.New(h.Store, store, clock.Fixed{T: testNow}, messagingmaint.Config{Retention: retention, Budget: budget})
	if err != nil {
		t.Fatal(err)
	}
	return bench{Harness: h, service: service, store: store}
}

func (b bench) run(t *testing.T) (queue.Job, messagingmaint.Receipt) {
	t.Helper()
	b.Start(map[string]queue.Handler{messagingmaint.Kind: b.service})
	return b.tick(t, 0)
}

// tick runs the cleanup of the hour that is hours after the test's own, on started workers.
func (b bench) tick(t *testing.T, hours int) (queue.Job, messagingmaint.Receipt) {
	t.Helper()
	tick := messagingmaint.TickAt(testNow.Add(time.Duration(hours) * time.Hour))
	if _, err := b.service.Admit(context.Background(), tick); err != nil {
		t.Fatal(err)
	}
	job := b.Settled(messagingmaint.Key(tick))
	receipt, _ := messagingmaint.Stored(job.Checkpoint)
	return job, receipt
}

func succeeded(t *testing.T, job queue.Job) {
	t.Helper()
	if job.Outcome == nil || *job.Outcome != queue.TerminalSuccess || job.Step != messagingmaint.StepSwept {
		t.Fatalf("job did not finish: outcome %v step %q reason %v", job.Outcome, job.Step, job.Reason)
	}
}

func TestNewRefusesAServiceWithoutAStoreAClockOrABudget(t *testing.T) {
	t.Parallel()
	h := queuetest.Open(t, queuetest.Policy(), messagingmaint.Declaration())
	budget, err := rules.NewBudget(100, 1000)
	if err != nil {
		t.Fatal(err)
	}
	good := messagingmaint.Config{Budget: budget}
	if _, err := messagingmaint.New(h.Store, newMemory(), clock.Fixed{T: testNow}, good); err != nil {
		t.Fatalf("a complete service was refused: %v", err)
	}
	if _, err := messagingmaint.New(nil, newMemory(), clock.Fixed{T: testNow}, good); !errors.Is(err, messagingmaint.ErrInvalid) {
		t.Errorf("no queue: %v", err)
	}
	if _, err := messagingmaint.New(h.Store, nil, clock.Fixed{T: testNow}, good); !errors.Is(err, messagingmaint.ErrInvalid) {
		t.Errorf("no store: %v", err)
	}
	if _, err := messagingmaint.New(h.Store, newMemory(), nil, good); !errors.Is(err, messagingmaint.ErrInvalid) {
		t.Errorf("no clock: %v", err)
	}
	if _, err := messagingmaint.New(h.Store, newMemory(), clock.Fixed{T: testNow}, messagingmaint.Config{}); !errors.Is(err, messagingmaint.ErrInvalid) {
		t.Errorf("no budget: %v", err)
	}
}

func TestAnEmptyStoreLeavesAReceiptOfZeros(t *testing.T) {
	t.Parallel()
	b := open(t, newMemory(), 100, 1000)
	job, receipt := b.run(t)
	succeeded(t, job)
	if receipt.Attempts != 1 || receipt.RetentionDays != 30 || receipt.Limit != 100 || receipt.Examine != 1000 || !receipt.Now.Equal(testNow) {
		t.Fatalf("receipt header: %+v", receipt)
	}
	for _, pass := range messagingmaint.Passes() {
		tally, ran := receipt.Passes[pass]
		if !ran || tally.Examined != 0 || tally.Removed != 0 || !tally.Exhausted || !tally.OldestKept.IsZero() {
			t.Errorf("pass %s: ran=%v tally=%+v, want a recorded pass of zeros that reached the end", pass, ran, tally)
		}
	}
	if len(b.Reports()) != 0 {
		t.Fatalf("workers reported: %v", b.Reports())
	}
}

func TestEachPassRemovesWhatItsRuleAllowsAndCountsWhatItKeeps(t *testing.T) {
	t.Parallel()
	linked := identity("linked", 2*time.Hour)
	linked.candidate.Linked = true
	store := newMemory(
		proof("expired", "uid-test-a", time.Minute),
		proof("no-owner", "", time.Hour),
		proof("deleting", "uid-test-b", 2*time.Hour).answering(messagingmaint.KeptOwnerDeleting),
		identity("silent", time.Hour),
		identity("busy", 3*time.Hour).answering(messagingmaint.KeptRunning),
		linked,
		inbox("channel_identities/known/inbox/done", time.Hour),
		inbox("users/uid-test-a/inbox/done", 2*time.Hour),
		waitlist("uid-test-a", time.Minute),
		waitlist("uid-test-b", time.Hour).answering(messagingmaint.KeptOwnerDeleting),
	)
	b := open(t, store, 100, 1000)
	job, receipt := b.run(t)
	succeeded(t, job)
	want := map[messagingmaint.Pass]messagingmaint.Tally{
		messagingmaint.PassProofs: {Examined: 3, Removed: 1, Exhausted: true, OldestKept: testNow.Add(-2 * time.Hour),
			Kept: kept(messagingmaint.KeptMalformed, messagingmaint.KeptOwnerDeleting)},
		messagingmaint.PassIdentities: {Examined: 3, Removed: 1, Exhausted: true, OldestKept: testCutoff.Add(-3 * time.Hour),
			Kept: kept(messagingmaint.KeptRunning, messagingmaint.KeptLinked)},
		messagingmaint.PassInbox: {Examined: 2, Removed: 1, Exhausted: true, OldestKept: testCutoff.Add(-2 * time.Hour),
			Kept: kept(messagingmaint.KeptForeign)},
		messagingmaint.PassWaitlist: {Examined: 2, Removed: 1, Exhausted: true, OldestKept: testNow.Add(-time.Hour),
			Kept: kept(messagingmaint.KeptOwnerDeleting)},
	}
	for pass, expected := range want {
		got := receipt.Passes[pass]
		if got.Examined != expected.Examined || got.Removed != expected.Removed || got.Exhausted != expected.Exhausted ||
			!got.OldestKept.Equal(expected.OldestKept) || len(got.Kept) != len(expected.Kept) {
			t.Errorf("pass %s: got %+v, want %+v", pass, got, expected)
		}
		for reason, n := range expected.Kept {
			if got.Kept[reason] != n {
				t.Errorf("pass %s kept[%s] = %d, want %d", pass, reason, got.Kept[reason], n)
			}
		}
	}
	wantLeft := []string{
		"channel_identities/busy", "channel_identities/linked", "channel_link_proofs/deleting", "channel_link_proofs/no-owner",
		"users/uid-test-a/inbox/done", "users/uid-test-b/channel_waitlist/imessage",
	}
	if left := store.paths(); !slices.Equal(left, wantLeft) {
		t.Fatalf("rows left = %v, want %v", left, wantLeft)
	}
	for _, never := range []string{"channel_link_proofs/no-owner", "channel_identities/linked", "users/uid-test-a/inbox/done"} {
		if slices.Contains(store.removes, never) {
			t.Errorf("the store was asked to remove %s, which the rule keeps", never)
		}
	}
}

func TestKeptRowsAtTheHeadDoNotStarveThePass(t *testing.T) {
	t.Parallel()
	var rows []row
	for i := range 5 {
		rows = append(rows, identity("stuck-"+string(rune('a'+i)), time.Duration(100-i)*time.Hour).answering(messagingmaint.KeptRunning))
	}
	for i := range 4 {
		rows = append(rows, identity("silent-"+string(rune('a'+i)), time.Duration(10-i)*time.Hour))
	}
	b := open(t, newMemory(rows...), 3, 30)
	job, receipt := b.run(t)
	succeeded(t, job)
	got := receipt.Passes[messagingmaint.PassIdentities]
	if got.Removed != 3 || got.Kept[messagingmaint.KeptRunning] != 5 || got.Exhausted {
		t.Fatalf("identities: %+v, want the 3 oldest removable rows gone past 5 kept ones, with more left", got)
	}
	if !got.OldestKept.Equal(testCutoff.Add(-100 * time.Hour)) {
		t.Fatalf("oldest kept = %v, want the first stuck row", got.OldestKept)
	}
	if left := b.store.paths(); !slices.Contains(left, "channel_identities/silent-d") || slices.Contains(left, "channel_identities/silent-a") {
		t.Fatalf("rows left = %v: the newest removable row stays for the next run, the oldest goes", left)
	}
}

func TestAPassThatOnlyKeepsStopsAtTheExamineBudget(t *testing.T) {
	t.Parallel()
	var rows []row
	for i := range 20 {
		rows = append(rows, proof("deleting-"+string(rune('a'+i)), "uid-test-a", time.Duration(i+1)*time.Minute).answering(messagingmaint.KeptOwnerDeleting))
	}
	b := open(t, newMemory(rows...), 3, 7)
	job, receipt := b.run(t)
	succeeded(t, job)
	got := receipt.Passes[messagingmaint.PassProofs]
	if got.Examined != 7 || got.Removed != 0 || got.Exhausted || got.Kept[messagingmaint.KeptOwnerDeleting] != 7 {
		t.Fatalf("proofs: %+v, want exactly the examine budget looked at and nothing removed", got)
	}
}

func TestReceiptAddsUpAcrossARetryThatResumesAtTheFailedPass(t *testing.T) {
	t.Parallel()
	store := newMemory(
		proof("expired", "uid-test-a", time.Minute),
		inbox("channel_identities/known/inbox/first", 3*time.Hour),
		inbox("channel_identities/known/inbox/second", 2*time.Hour),
		waitlist("uid-test-a", time.Minute),
	)
	// The first inbox delete lands, the second fails once.
	store.failures[messagingmaint.PassInbox] = []error{nil, classified{queue.Retry(causeStoreDown, 0)}}
	b := open(t, store, 100, 1000)
	job, receipt := b.run(t)
	succeeded(t, job)
	if receipt.Attempts != 2 {
		t.Fatalf("attempts = %d, want 2", receipt.Attempts)
	}
	if store.scans[messagingmaint.PassProofs] != 1 || store.scans[messagingmaint.PassIdentities] != 1 {
		t.Fatalf("scans = %v: passes that finished must not run again", store.scans)
	}
	if store.scans[messagingmaint.PassInbox] != 2 || store.scans[messagingmaint.PassWaitlist] != 1 {
		t.Fatalf("scans = %v: the failed pass runs again, later passes once", store.scans)
	}
	if got := receipt.Passes[messagingmaint.PassInbox]; got.Removed != 2 || !got.Exhausted {
		t.Fatalf("inbox: %+v, want both rows removed across the two attempts", got)
	}
	if receipt.Passes[messagingmaint.PassProofs].Removed != 1 || receipt.Passes[messagingmaint.PassWaitlist].Removed != 1 {
		t.Fatalf("receipt lost a pass: %+v", receipt.Passes)
	}
	if left := store.paths(); len(left) != 0 {
		t.Fatalf("rows left = %v", left)
	}
}

func TestStoreFailuresMapToDeclaredCauses(t *testing.T) {
	t.Parallel()
	cases := map[string]struct {
		failure error
		want    queue.Cause
	}{
		"a failure the store says will repeat parks with the store's cause": {classified{queue.Fail(causeStoreRejected)}, causeStoreRejected},
		"a failure nobody classified is retried, then parks as step_failed": {errors.New("unclassified"), messagingmaint.CauseStepFailed},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			store := newMemory(proof("expired", "uid-test-a", time.Minute), waitlist("uid-test-a", time.Minute))
			for range 8 {
				store.failures[messagingmaint.PassProofs] = append(store.failures[messagingmaint.PassProofs], tc.failure)
			}
			b := open(t, store, 100, 1000)
			job, receipt := b.run(t)
			if job.Outcome == nil || *job.Outcome != queue.TerminalFailure || job.Reason == nil || *job.Reason != tc.want {
				t.Fatalf("outcome %v reason %v, want failure with %s", job.Outcome, job.Reason, tc.want)
			}
			if job.Step != string(messagingmaint.PassProofs) || receipt.Attempts < 1 {
				t.Fatalf("step %q receipt %+v: a parked job says which pass stopped it", job.Step, receipt)
			}
			if left := store.paths(); len(left) != 2 {
				t.Fatalf("rows left = %v: nothing may be removed past a failing pass", left)
			}
		})
	}
}

func TestAnUnreadableJobParksInsteadOfLooping(t *testing.T) {
	t.Parallel()
	b := open(t, newMemory(proof("expired", "uid-test-a", time.Minute)), 100, 1000)
	job, err := messagingmaint.NewJob(messagingmaint.TickAt(testNow))
	if err != nil {
		t.Fatal(err)
	}
	job.Meta = []byte(`{"tick":"not a tick"}`)
	if _, err := b.Store.Enqueue(context.Background(), job); err != nil {
		t.Fatal(err)
	}
	b.Start(map[string]queue.Handler{messagingmaint.Kind: b.service})
	settled := b.Settled(job.Key)
	if settled.Outcome == nil || *settled.Outcome != queue.TerminalFailure || *settled.Reason != messagingmaint.CauseInputUnreadable {
		t.Fatalf("outcome %v reason %v", settled.Outcome, settled.Reason)
	}
	if len(b.store.removes) != 0 {
		t.Fatalf("an unreadable job removed %v", b.store.removes)
	}
}

func TestTwoRunnersOneTickSweepOnce(t *testing.T) {
	t.Parallel()
	store := newMemory(
		proof("expired-a", "uid-test-a", time.Minute), proof("expired-b", "uid-test-b", 2*time.Minute),
		identity("silent", time.Hour), inbox("channel_identities/known/inbox/done", time.Hour), waitlist("uid-test-a", time.Minute),
	)
	store.hold = make(chan struct{})
	b := open(t, store, 100, 1000)
	tick := messagingmaint.TickAt(testNow)
	var admitted sync.WaitGroup
	keys := make([]string, 2)
	for runner := range 2 {
		admitted.Go(func() {
			job, err := b.service.Admit(context.Background(), tick)
			if err != nil {
				t.Errorf("runner %d admit: %v", runner, err)
				return
			}
			keys[runner] = job.Key
		})
	}
	admitted.Wait()
	if keys[0] != keys[1] || keys[0] != messagingmaint.Key(tick) {
		t.Fatalf("two runners of one tick admitted %q and %q", keys[0], keys[1])
	}
	// A later tick queues behind it in the same lane.
	later := messagingmaint.TickAt(testNow.Add(time.Hour))
	if _, err := b.service.Admit(context.Background(), later); err != nil {
		t.Fatal(err)
	}
	// Two runners: two independent sets of workers on the same queue.
	b.Start(map[string]queue.Handler{messagingmaint.Kind: b.service})
	b.Start(map[string]queue.Handler{messagingmaint.Kind: b.service})
	b.Until(messagingmaint.Key(tick), "a runner holds it", func(j queue.Job) bool { return j.State == queue.StateLeased })
	if state := b.Until(messagingmaint.Key(later), "it is admitted", func(queue.Job) bool { return true }).State; state == queue.StateLeased {
		t.Fatal("the next tick ran while the first was still held")
	}
	close(store.hold)
	first := b.Settled(messagingmaint.Key(tick))
	second := b.Settled(messagingmaint.Key(later))
	succeeded(t, first)
	succeeded(t, second)
	if first.Attempts != 1 {
		t.Fatalf("the tick was claimed %d times, want once", first.Attempts)
	}
	if got := store.overlap.Load(); got != 1 {
		t.Fatalf("%d callers were inside the store at once, want 1", got)
	}
	firstReceipt, _ := messagingmaint.Stored(first.Checkpoint)
	secondReceipt, _ := messagingmaint.Stored(second.Checkpoint)
	removed := 0
	for _, pass := range messagingmaint.Passes() {
		removed += firstReceipt.Passes[pass].Removed
		if n := secondReceipt.Passes[pass].Removed; n != 0 {
			t.Errorf("the later tick removed %d %s rows the first had already removed", n, pass)
		}
	}
	if removed != 5 || len(store.removes) != 5 {
		t.Fatalf("first tick removed %d rows in %d store calls, want 5 and 5", removed, len(store.removes))
	}
	if len(b.Reports()) != 0 {
		t.Fatalf("workers reported: %v", b.Reports())
	}
}
