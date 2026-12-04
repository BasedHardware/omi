package rules

import (
	"fmt"
	"slices"
	"testing"
	"time"
)

func TestMergeStrictAndBoundedHeadWait(t *testing.T) {
	t.Parallel()
	now := time.Unix(1700000000, 0).UTC()
	a := mergeRow("a", 10, Pending, true, time.Time{})
	b := mergeRow("b", 20, ResultReady, true, now.Add(-10*time.Second))
	c := mergeRow("c", 30, ResultReady, true, now.Add(-30*time.Second))
	// Python test_reliability_experiment_merge_wait.py tests strict off/on,
	// both sides of the deadline, and longest-ready versus capture order.
	cases := []struct {
		name string
		wait time.Duration
		at   time.Time
		rows []MergeCandidate
		want []string
		wake time.Time
	}{
		{name: "strict blocks ready successors", at: now, rows: []MergeCandidate{b, a, c}},
		{name: "longest ready arms deadline", wait: time.Minute, at: now, rows: []MergeCandidate{b, a, c}, wake: now.Add(30 * time.Second)},
		{name: "oldest ready clock releases first capture at deadline", wait: time.Minute, at: now.Add(30 * time.Second), rows: []MergeCandidate{b, a, c}, want: []string{"b", "c"}},
		{name: "elapsed wait drains ready rows in capture order", wait: time.Minute, at: now.Add(50 * time.Second), rows: []MergeCandidate{b, a, c}, want: []string{"b", "c"}},
		{name: "revalidated head became ready", wait: time.Minute, at: now, rows: []MergeCandidate{b, c, mergeRow("a", 10, ResultReady, true, now)}, want: []string{"a", "b", "c"}},
		{name: "missing receipt holds order", wait: time.Minute, at: now, rows: []MergeCandidate{b, {Unit: a.Unit, State: ResultReady}}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			before := slices.Clone(tc.rows)
			result := NextCommits(MergeInput{Pending: tc.rows, Now: tc.at, Policy: MergePolicy{HeadWait: tc.wait}})
			checkMergeOrder(t, result, tc.want, tc.wake)
			if !slices.EqualFunc(tc.rows, before, func(a, b MergeCandidate) bool {
				return a.Unit.Position == b.Unit.Position && a.State == b.State && a.Result == b.Result
			}) {
				t.Fatal("the rule mutated its snapshot")
			}
		})
	}
}

func TestMergeFreshFirstAndRecovery(t *testing.T) {
	t.Parallel()
	now := time.Unix(1700000000, 0).UTC()
	catchup := mergeRow("catchup", 1, ResultReady, false, now)
	backlog := catchup
	backlog.BacklogHeld = true
	unready := mergeRow("old", 2, Pending, false, time.Time{})
	fresh := mergeRow("fresh", 3, ResultReady, true, now)
	firstFresh := mergeRow("first_fresh", 2.5, Pending, true, time.Time{})
	goneFresh := firstFresh
	goneFresh.State = Dead
	recovered := mergeRow("recovered", 4, ResultReady, false, now)
	recovered.RecoveredRelease = true
	// Python test_batch_pipeline_merge_fresh_first.py and
	// test_batch_pipeline_recovered_release.py supply the capture/depth cases.
	cases := []struct {
		name string
		head Head
		rows []MergeCandidate
		want []string
		wake time.Time
	}{
		{name: "strict head gets first refusal below cap", rows: []MergeCandidate{catchup, fresh}, want: []string{"catchup", "fresh"}},
		{name: "fresh passes unready catch-up", rows: []MergeCandidate{unready, fresh}, want: []string{"fresh"}},
		{name: "fresh passes a depth hold", head: Head{Sequence: 1}, rows: []MergeCandidate{catchup, fresh}, want: []string{"fresh"}},
		{name: "fresh passes held provider backlog", rows: []MergeCandidate{backlog, fresh}, want: []string{"fresh"}},
		{name: "fresh waits behind earlier fresh", rows: []MergeCandidate{backlog, firstFresh, fresh}, wake: now.Add(time.Minute)},
		{name: "gone fresh head can be passed early", rows: []MergeCandidate{backlog, goneFresh, fresh}, want: []string{"fresh"}},
		{name: "recovered passes a depth hold", head: Head{Sequence: 1}, rows: []MergeCandidate{catchup, recovered}, want: []string{"recovered"}},
		{name: "fresh goes before a recovery wake", head: Head{Sequence: 1}, rows: []MergeCandidate{catchup, fresh, recovered}, want: []string{"fresh", "recovered"}},
		{name: "exact recovery does not make provider backlog fresh", rows: []MergeCandidate{backlog, {Unit: recovered.Unit, State: ResultReady, Result: recovered.Result, BacklogHeld: true, RecoveredRelease: true}}},
		{name: "projection frees depth", head: Head{Sequence: 1, ProjectedSequence: 1}, rows: []MergeCandidate{catchup}, want: []string{"catchup"}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			result := NextCommits(MergeInput{Head: tc.head, Pending: tc.rows, Now: now, Policy: MergePolicy{
				HeadWait: time.Minute, FreshFirst: true, GoneHeadSkip: true, ProjectionDepthLimit: 1,
			}})
			checkMergeOrder(t, result, tc.want, tc.wake)
		})
	}
}

func TestMergeFreshGateUsesFirstReadyFreshClock(t *testing.T) {
	t.Parallel()
	now := time.Unix(1700000000, 0).UTC()
	old := mergeRow("catchup", 1, ResultReady, false, now)
	old.BacklogHeld = true
	head := mergeRow("first_fresh", 2, Pending, true, time.Time{})
	fresh := mergeRow("first_ready", 3, ResultReady, true, now)
	waiter := mergeRow("longest_ready", 4, ResultReady, true, now.Add(-time.Minute))
	in := MergeInput{Now: now, Pending: []MergeCandidate{old, head, fresh, waiter},
		Policy: MergePolicy{HeadWait: time.Minute, FreshFirst: true}}
	checkMergeOrder(t, NextCommits(in), nil, now.Add(time.Minute))
	in.Pending[2].ReadyAt = time.Time{}
	checkMergeOrder(t, NextCommits(in), []string{"first_ready", "longest_ready"}, time.Time{})
}

func TestMergeElapsedWaitReopensFreshGateBehindHeldBacklog(t *testing.T) {
	t.Parallel()
	now := time.Unix(1700000000, 0).UTC()
	head := mergeRow("fresh_head", 1, Pending, true, time.Time{})
	backlog := mergeRow("backlog", 2, ResultReady, false, now.Add(-time.Minute))
	backlog.BacklogHeld = true
	fresh := mergeRow("fresh", 3, ResultReady, true, now)
	in := MergeInput{Now: now, Pending: []MergeCandidate{head, backlog, fresh},
		Policy: MergePolicy{HeadWait: time.Minute, FreshFirst: true}}
	checkMergeOrder(t, NextCommits(in), nil, now.Add(time.Minute))
	in.Now = now.Add(time.Minute)
	checkMergeOrder(t, NextCommits(in), []string{"fresh"}, time.Time{})
}

func TestMergeGoneHeadRequiresEveryEarlierRow(t *testing.T) {
	t.Parallel()
	now := time.Unix(1700000000, 0).UTC()
	old := now.Add(-48 * time.Hour)
	candidate := mergeRow("ready", 100, ResultReady, true, now)
	dead := mergeRow("dead", 1, Dead, true, time.Time{})
	pending := mergeRow("pending", 2, Pending, true, time.Time{})
	pending.HeadSince = old
	vendor := pending
	vendor.Unit.Route = Provider
	vendor.State = Held
	cases := []struct {
		name string
		row  MergeCandidate
		gone bool
	}{
		{name: "dead", row: dead, gone: true},
		{name: "recent requeue may arrive", row: withMergeDue(pending, now)},
		{name: "old on both clocks", row: withMergeDue(pending, old), gone: true},
		{name: "unknown availability keeps wait", row: pending},
		{name: "strictly later than full wait", row: withMergeDue(pending, now.Add(time.Minute+time.Microsecond)), gone: true},
		{name: "exact end of wait still live", row: withMergeDue(pending, now.Add(time.Minute))},
		{name: "live GPU lease", row: MergeCandidate{Unit: pending.Unit, State: Pending, HeadSince: old, LeaseUntil: now.Add(time.Minute)}},
		{name: "recently expired GPU lease", row: MergeCandidate{Unit: pending.Unit, State: Pending, HeadSince: old, LeaseUntil: now.Add(-time.Minute)}},
		{name: "lease expired on both clocks", row: MergeCandidate{Unit: pending.Unit, State: Pending, HeadSince: old, LeaseUntil: old}, gone: true},
		{name: "privacy fence", row: MergeCandidate{Unit: pending.Unit, State: Fenced, HeadSince: old}},
		{name: "unknown provider redrive keeps wait", row: vendor},
		{name: "provider redrive within wait", row: withMergeDue(vendor, now.Add(time.Minute))},
		{name: "provider redrive after wait", row: withMergeDue(vendor, now.Add(2*time.Minute)), gone: true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			in := MergeInput{Now: now, Pending: []MergeCandidate{dead, tc.row, candidate}, Policy: MergePolicy{HeadWait: time.Minute, GoneHeadSkip: true}}
			if tc.row.Unit.Key == dead.Unit.Key {
				in.Pending = in.Pending[1:]
			}
			if tc.gone {
				checkMergeOrder(t, NextCommits(in), []string{"ready"}, time.Time{})
			} else {
				checkMergeOrder(t, NextCommits(in), nil, now.Add(time.Minute))
			}
			in.Policy.GoneHeadSkip = false
			checkMergeOrder(t, NextCommits(in), nil, now.Add(time.Minute))
		})
	}
}

func TestMergeGoneHeadPageAndWaitSwitch(t *testing.T) {
	t.Parallel()
	now := time.Unix(1700000000, 0).UTC()
	var blockers []MergeCandidate
	for i := range 32 {
		blockers = append(blockers, mergeRow(fmt.Sprintf("gone-%02d", i), float64(i), Dead, true, time.Time{}))
	}
	ready := mergeRow("ready", 100, ResultReady, true, now)
	in := MergeInput{Now: now, Policy: MergePolicy{HeadWait: time.Minute, GoneHeadSkip: true}, Pending: append(slices.Clone(blockers), ready)}
	checkMergeOrder(t, NextCommits(in), nil, now.Add(time.Minute))
	in.Pending = in.Pending[1:]
	checkMergeOrder(t, NextCommits(in), []string{"ready"}, time.Time{})
	in.Policy.HeadWait = 0
	checkMergeOrder(t, NextCommits(in), nil, time.Time{})
}

func TestMergeLateCaptureUsesLogTailAndKeepsWatermark(t *testing.T) {
	t.Parallel()
	now := time.Unix(1700000000, 0).UTC()
	watermark := Position{CaptureAt: 10.25, SegmentID: "m"}
	head := Head{Sequence: 17, Tail: "tail", Watermark: &watermark, ProjectedSequence: 16}
	rows := []MergeCandidate{
		mergeRow("z", 10.25, ResultReady, true, now), mergeRow("a", 10.25, ResultReady, true, now),
		mergeRow("before", 10.249999999999998, ResultReady, true, now),
	}
	result := NextCommits(MergeInput{Head: head, Pending: rows, Now: now})
	checkMergeOrder(t, result, []string{"before", "a", "z"}, time.Time{})
	for i, want := range []struct {
		previous string
		late     bool
	}{{"tail", true}, {"before", true}, {"a", false}} {
		entry := result.Appends[i]
		if entry.Sequence != int64(18+i) || entry.Previous != want.previous || entry.Late != want.late || !entry.CommitAt.Equal(now) {
			t.Fatalf("append %d: %+v", i, entry)
		}
	}
	if result.Head.Tail != "z" || *result.Head.Watermark != rows[0].Unit.Position || result.Head.ProjectedSequence != 16 {
		t.Fatalf("cursor: %+v", result.Head)
	}
	lateOnly := NextCommits(MergeInput{Head: head, Pending: rows[1:], Now: now})
	if lateOnly.Head.Watermark != &watermark || lateOnly.Head.Tail != "a" {
		t.Fatal("late captures changed the chronological watermark")
	}
}

func mergeRow(id string, capture float64, state UnitState, fresh bool, readyAt time.Time) MergeCandidate {
	row := MergeCandidate{
		Unit:  Unit{Key: UnitKey{OwnerID: "owner", Epoch: 1, SegmentID: id}, Position: Position{CaptureAt: capture, SegmentID: id}, FreshCapture: fresh},
		State: state, ReadyAt: readyAt,
	}
	if state == ResultReady {
		row.Result = &ResultReceipt{Operation: "result:" + id, Object: ObjectRef{URI: "synthetic/" + id, Generation: 1}}
	}
	return row
}

func withMergeDue(row MergeCandidate, due time.Time) MergeCandidate {
	row.AvailableAt = due
	return row
}

func checkMergeOrder(t *testing.T, result MergeDecision, want []string, wake time.Time) {
	t.Helper()
	var got []string
	for _, entry := range result.Appends {
		got = append(got, entry.Unit.SegmentID)
	}
	if !slices.Equal(got, want) || !result.WakeAt.Equal(wake) {
		t.Fatalf("order %v, wake %v, want %v, %v", got, result.WakeAt, want, wake)
	}
}
