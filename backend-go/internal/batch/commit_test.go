package batch

import (
	"context"
	"slices"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type commitCut uint8

const (
	noCommitCut commitCut = iota
	beforeCommit
	beforeLogWrite
	afterLogWrite
	beforeDoneThen
)

type commitFault struct {
	cut  commitCut
	used atomic.Bool
}

func (f *commitFault) crash(cut commitCut, segment string) bool {
	return segment == "b" && f.cut == cut && f.used.CompareAndSwap(false, true)
}

type interruptCommit struct {
	CommitHandler
	fault *commitFault
}

func (h interruptCommit) Work(ctx context.Context, run *queue.Run) queue.Outcome {
	if h.fault.crash(beforeCommit, run.Job().Subject) {
		return queue.Abort()
	}
	out := h.CommitHandler.Work(ctx, run)
	if h.fault.crash(beforeDoneThen, run.Job().Subject) {
		return queue.Abort()
	}
	return out
}

// memoryCommitStore models only the transaction and receipt contract. Queue
// claims, leases, yields, and DoneThen run against the real queue in Postgres.
type memoryCommitStore struct {
	mu    sync.Mutex
	clock clock.Clock
	rows  []rules.MergeCandidate
	head  rules.Head
	log   []rules.LogEntry
	fault *commitFault
}

func (s *memoryCommitStore) Commit(ctx context.Context, g queue.Guarded, req CommitRequest, decide CommitRule) (CommitResult, error) {
	if err := g.Err(); err != nil {
		return CommitResult{}, err
	}
	if g.Tenant() != req.Key.OwnerID {
		return CommitResult{}, queue.ErrErased
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if err := ctx.Err(); err != nil {
		return CommitResult{}, err
	}
	rows := slices.Clone(s.rows)
	index := slices.IndexFunc(rows, func(row rules.MergeCandidate) bool { return row.Unit.Key == req.Key })
	now := s.clock.Now()
	if index >= 0 {
		row := &rows[index]
		if row.Result != nil && !sameTestReceipt(*row.Result, req.Receipt) {
			return CommitResult{}, ErrInvalidJob
		}
		if row.State == rules.Pending {
			row.State, row.Result, row.ReadyAt = rules.ResultReady, &req.Receipt, now
		}
	} else if !slices.ContainsFunc(s.log, func(entry rules.LogEntry) bool {
		return entry.Unit == req.Key && sameTestReceipt(entry.Result, req.Receipt)
	}) {
		return CommitResult{}, queue.ErrErased
	}
	decision := decide(rules.MergeInput{Head: s.head, Pending: rows, Now: now, Policy: req.Policy, ScanExhausted: true})
	if s.fault.crash(beforeLogWrite, req.Key.SegmentID) {
		return CommitResult{}, queue.ErrLease
	}
	s.rows = slices.DeleteFunc(rows, func(row rules.MergeCandidate) bool {
		return slices.ContainsFunc(decision.Appends, func(entry rules.LogEntry) bool { return entry.Unit == row.Unit.Key })
	})
	s.log = append(s.log, decision.Appends...)
	s.head = decision.Head
	if s.fault.crash(afterLogWrite, req.Key.SegmentID) {
		return CommitResult{}, queue.ErrLease
	}
	result := CommitResult{Decision: decision, PendingProjection: slices.Clone(s.log)}
	for _, entry := range s.log {
		if entry.Unit == req.Key {
			result.RequestCommitted, result.RequestEntry = true, &entry
			break
		}
	}
	return result, nil
}

func TestCommitReclaimPreservesLogAndSuccessors(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name string
		cut  commitCut
	}{
		{"uninterrupted", noCommitCut},
		{"after queue claim", beforeCommit},
		{"before owner transaction commit", beforeLogWrite},
		{"after owner transaction commit", afterLogWrite},
		{"before queue completion and successor insertion", beforeDoneThen},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			now := time.Unix(1700000000, 0).UTC()
			fixture := newCommitFixture(t, clock.Fixed{T: now}, tc.cut, rules.Dead)
			handler := CommitHandler{Store: fixture.store, Clock: fixture.store.clock, Policy: rules.MergePolicy{
				HeadWait: time.Minute, GoneHeadSkip: true,
			}}
			fixture.start(handler)
			b := fixture.enqueue("b")
			settled := assertCommitSettled(t, fixture.harness, b.Key)
			if tc.cut != noCommitCut && (!fixture.store.fault.used.Load() || settled.Attempts < 2) {
				t.Fatalf("missing reclaim after the injected crash: attempts %d", settled.Attempts)
			}
			fixture.store.mu.Lock()
			fixture.store.rows[0].State = rules.Pending
			fixture.store.mu.Unlock()
			a := fixture.enqueue("a")
			assertCommitSettled(t, fixture.harness, a.Key)
			assertCommitSuccessor(t, fixture.harness, "b", 1)
			assertCommitSuccessor(t, fixture.harness, "a", 2)
			fixture.store.mu.Lock()
			defer fixture.store.mu.Unlock()
			want := []rules.LogEntry{
				{Unit: testCommitKey("b"), Position: rules.Position{CaptureAt: 2, SegmentID: "b"}, Result: *testCommitReceipt("b"), Sequence: 1, CommitAt: now},
				{Unit: testCommitKey("a"), Position: rules.Position{CaptureAt: 1, SegmentID: "a"}, Result: *testCommitReceipt("a"), Sequence: 2, Previous: "b", Late: true, CommitAt: now},
			}
			if !slices.EqualFunc(fixture.store.log, want, sameTestLogEntry) || *fixture.store.head.Watermark != want[0].Position || fixture.store.head.Tail != "a" {
				t.Fatalf("log differs after replay: %+v", fixture.store.log)
			}
		})
	}
}

func TestCommitWaitSurvivesWorkerRestartAndRefundsAttempt(t *testing.T) {
	t.Parallel()
	fixture := newCommitFixture(t, clock.System{}, noCommitCut, rules.Pending)
	const wait = 10 * time.Second
	handler := CommitHandler{
		Store: fixture.store, Clock: fixture.store.clock, Policy: rules.MergePolicy{HeadWait: wait},
		RecheckAfter: time.Hour,
	}
	workers := fixture.start(handler)
	b := fixture.enqueue("b")
	waiting := fixture.harness.Until(b.Key, "the head wait was persisted", func(job queue.Job) bool {
		return job.State == queue.StateWaiting && job.Reason != nil && *job.Reason == CauseHeadWait
	})
	workers.Stop()
	if waiting.Attempts != 0 {
		t.Fatalf("head wait spent %d attempts", waiting.Attempts)
	}
	fixture.start(handler)
	if job := assertCommitSettled(t, fixture.harness, b.Key); job.Attempts != 1 {
		t.Fatalf("unexpected attempts after the wake: %d", job.Attempts)
	}
	assertCommitSuccessor(t, fixture.harness, "b", 1)
}

func TestCommitConcurrentReceiptsShareOnePredecessorChain(t *testing.T) {
	t.Parallel()
	c := clock.Fixed{T: time.Unix(1700000000, 0).UTC()}
	fixture := newCommitFixture(t, c, noCommitCut, rules.Pending)
	fixture.enqueue("b")
	fixture.enqueue("a")
	fixture.start(CommitHandler{Store: fixture.store, Clock: c, RecheckAfter: time.Millisecond})
	assertCommitSuccessor(t, fixture.harness, "a", 1)
	assertCommitSuccessor(t, fixture.harness, "b", 2)
	fixture.store.mu.Lock()
	defer fixture.store.mu.Unlock()
	log := fixture.store.log
	if len(log) != 2 || log[0].Unit.SegmentID != "a" || log[0].Previous != "" || log[1].Unit.SegmentID != "b" || log[1].Previous != "a" {
		t.Fatalf("invalid chain: %+v", log)
	}
}

type commitFixture struct {
	t       *testing.T
	store   *memoryCommitStore
	harness *queuetest.Harness
}

func newCommitFixture(t *testing.T, dbClock clock.Clock, cut commitCut, headState rules.UnitState) commitFixture {
	t.Helper()
	cfg := queuetest.Policy()
	return commitFixture{
		t: t, harness: queuetest.Open(t, cfg, Declarations()...),
		store: &memoryCommitStore{
			clock: dbClock, fault: &commitFault{cut: cut}, rows: []rules.MergeCandidate{
				{State: headState, Unit: Unit{Key: testCommitKey("a"), Position: rules.Position{CaptureAt: 1, SegmentID: "a"}, FreshCapture: true}},
				{State: rules.Pending, Unit: Unit{Key: testCommitKey("b"), Position: rules.Position{CaptureAt: 2, SegmentID: "b"}, FreshCapture: true}},
			},
		},
	}
}

func testCommitKey(segment string) UnitKey {
	return UnitKey{OwnerID: "owner", Epoch: 1, SegmentID: segment}
}

func testCommitReceipt(segment string) *ResultReceipt {
	return &ResultReceipt{Operation: "op_" + segment, Object: ObjectRef{URI: "synthetic/" + segment, Generation: 1}, Outcome: rules.Success}
}

func sameTestReceipt(a, b ResultReceipt) bool {
	return a.Operation == b.Operation && a.Object == b.Object && a.Outcome == b.Outcome
}

func sameTestLogEntry(a, b rules.LogEntry) bool {
	return a.Unit == b.Unit && a.Position == b.Position && a.Sequence == b.Sequence &&
		a.Previous == b.Previous && a.Late == b.Late && a.CommitAt.Equal(b.CommitAt) && sameTestReceipt(a.Result, b.Result)
}

func (f commitFixture) start(handler CommitHandler) *queue.Workers {
	f.t.Helper()
	return f.harness.Start(map[string]queue.Handler{
		string(KindCommit): interruptCommit{CommitHandler: handler, fault: f.store.fault},
	})
}

func (f commitFixture) enqueue(segment string) queue.NewJob {
	f.t.Helper()
	n, err := NewJob(Job{Kind: KindCommit, OwnerID: "owner", Epoch: 1, SegmentID: segment, CommitReceipt: testCommitReceipt(segment)})
	if err != nil {
		f.t.Fatal(err)
	}
	if _, err := f.harness.Store.Enqueue(f.t.Context(), n); err != nil {
		f.t.Fatal(err)
	}
	return n
}

func assertCommitSettled(t *testing.T, h *queuetest.Harness, jobKey string) queue.Job {
	t.Helper()
	job := h.Settled(jobKey)
	if *job.Outcome != queue.TerminalSuccess || job.Step != StepSettled {
		t.Fatalf("commit did not settle: %+v", job)
	}
	return job
}

func assertCommitSuccessor(t *testing.T, h *queuetest.Harness, segment string, sequence int64) {
	t.Helper()
	n, err := NewJob(Job{Kind: KindProject, OwnerID: "owner", Epoch: 1, SegmentID: segment, LogSequence: sequence})
	if err != nil {
		t.Fatal(err)
	}
	// Wait for the corresponding commit job first. The successor must exist
	// immediately once queue completion is visible.
	commit, err := NewJob(Job{Kind: KindCommit, OwnerID: "owner", Epoch: 1, SegmentID: segment,
		CommitReceipt: testCommitReceipt(segment)})
	if err != nil {
		t.Fatal(err)
	}
	assertCommitSettled(t, h, commit.Key)
	j, err := h.Store.Get(t.Context(), n.Key)
	if err != nil {
		t.Fatal(err)
	}
	decoded, err := DecodeJob(j)
	if err != nil || decoded.LogSequence != sequence || !j.Ordered || j.Attempts != 0 {
		t.Fatalf("invalid successor: %+v, %v", j, err)
	}
}
