package rules

import (
	"cmp"
	"slices"
	"time"
)

// NextCommits drains a contiguous pending prefix read under the owner row lock.
// A missing row beyond the prefix is never evidence that it is gone or ready.
// The store supplies only current merge members and stamps ReadyAt from the
// durable readiness clock (including the legacy provider settle-time fallback).
func NextCommits(in MergeInput) MergeDecision {
	pending := slices.Clone(in.Pending)
	slices.SortFunc(pending, func(a, b MergeCandidate) int {
		return comparePosition(a.Unit.Position, b.Unit.Position)
	})
	decision := MergeDecision{Head: in.Head}
	for len(pending) > 0 {
		pick, wakeAt := nextCommit(pending, decision.Head, in.Now, in.Policy)
		if pick < 0 {
			decision.WakeAt = wakeAt
			break
		}
		decision.Appends = append(decision.Appends, appendCommit(&decision.Head, pending[pick], in.Now))
		pending = slices.Delete(pending, pick, pick+1)
	}
	return decision
}

func comparePosition(a, b Position) int {
	if order := cmp.Compare(a.CaptureAt, b.CaptureAt); order != 0 {
		return order
	}
	return cmp.Compare(a.SegmentID, b.SegmentID)
}

// backend/utils/batch_pipeline/merge.py:939-995: the log tail and chronological
// watermark differ after a late capture. The predecessor is always the tail.
func appendCommit(head *Head, row MergeCandidate, now time.Time) LogEntry {
	position := row.Unit.Position
	late := head.Watermark != nil && comparePosition(position, *head.Watermark) <= 0
	previous := head.Tail
	if previous == "" && head.Watermark != nil {
		previous = head.Watermark.SegmentID
	}
	head.Sequence++
	head.Tail = position.SegmentID
	if !late {
		head.Watermark = &position
	}
	return LogEntry{
		Unit: row.Unit.Key, Position: position, Sequence: head.Sequence, Previous: previous,
		Late: late, CommitAt: now, Result: *row.Result,
	}
}

func nextCommit(rows []MergeCandidate, head Head, now time.Time, policy MergePolicy) (int, time.Time) {
	first := rows[0]
	depthEnabled := policy.ProjectionDepthLimit > 0
	overDepth := depthEnabled && head.Sequence-head.ProjectedSequence >= int64(policy.ProjectionDepthLimit)

	// backend/utils/batch_pipeline/merge.py:669-684,856-871,883-935: strict
	// capture order gets first refusal. Backlog holds are independent of depth.
	if canCommit(first, overDepth, false) {
		return 0, time.Time{}
	}

	// backend/utils/batch_pipeline/merge.py:768-804,1008-1039,1155-1179:
	// probe fresh work behind a backlog hold or a depth-controlled catch-up head.
	var freshWake time.Time
	if policy.FreshFirst && freshProbeAllowed(first, depthEnabled, overDepth) {
		pick, wake := nextFresh(rows, now, policy)
		if pick >= 0 {
			return pick, time.Time{}
		}
		freshWake = wake
	}

	// backend/utils/batch_pipeline/merge.py:732-754,1188-1203: a recovery wake
	// may release the exact recovered row after strict and fresh have refused.
	if pick := slices.IndexFunc(rows, func(row MergeCandidate) bool {
		return row.RecoveredRelease && canCommit(row, overDepth, true)
	}); pick >= 0 {
		return pick, time.Time{}
	}

	pick, ownerWake := nextAfterWait(rows, now, policy)
	if pick >= 0 && !canCommit(rows[pick], overDepth, false) {
		// backend/utils/batch_pipeline/merge.py:1270-1286: an elapsed wait
		// that selected held provider stock can reopen the fresh gate.
		if ownerWake.IsZero() && policy.FreshFirst && rows[pick].BacklogHeld {
			pick, ownerWake = freshAfterBacklog(rows, now, policy.HeadWait)
		} else {
			pick = -1
		}
	}
	return pick, earlierTime(freshWake, ownerWake)
}

// backend/utils/batch_pipeline/merge.py:1008-1025: a malformed ready
// receipt alone does not open the fresh gate.
func freshProbeAllowed(head MergeCandidate, depthEnabled, overDepth bool) bool {
	return head.BacklogHeld ||
		(depthEnabled && !head.Unit.FreshCapture && (head.State != ResultReady || overDepth))
}

func canCommit(row MergeCandidate, overDepth, recovery bool) bool {
	// backend/utils/batch_pipeline/merge.py:856-877,883-935.
	return row.State == ResultReady && row.Result != nil && !row.BacklogHeld &&
		(!overDepth || row.Unit.FreshCapture || recovery)
}

// backend/utils/batch_pipeline/merge.py:139-171,705-730,790-802: the first
// fresh capture wins, or the first ready fresh capture after the fresh wait.
func nextFresh(rows []MergeCandidate, now time.Time, policy MergePolicy) (int, time.Time) {
	ready, earlier := -1, 0
	for i, row := range rows {
		if !row.Unit.FreshCapture {
			continue
		}
		if row.State == ResultReady {
			ready = i
			break
		}
		earlier++
	}
	if ready < 0 || !canCommit(rows[ready], false, false) {
		return -1, time.Time{}
	}
	if earlier == 0 {
		return ready, time.Time{}
	}
	since := rows[ready].ReadyAt
	// The transactional gate uses the first ready fresh capture's clock.
	// Only an absent stamp falls back to the longest wait on a fresh page.
	if since.IsZero() {
		if earlier >= 32 {
			return -1, time.Time{}
		}
		since = freshPageReadySince(rows[ready:], 32-earlier)
	}
	return afterWait(rows, ready, earlier, since, now, policy, true)
}

// backend/utils/batch_pipeline/merge.py:42,139-169,710-714,1121-1123.
func freshPageReadySince(rows []MergeCandidate, remaining int) time.Time {
	var since time.Time
	for _, row := range rows {
		if !row.Unit.FreshCapture {
			continue
		}
		if row.State == ResultReady {
			since = earlierTime(since, row.ReadyAt)
		}
		remaining--
		if remaining == 0 {
			break
		}
	}
	return since
}

// backend/utils/batch_pipeline/merge.py:805-855,1211-1259: the owner-wide
// deadline comes from the longest-waiting result. Commit in capture order among
// ready rows, even if the row that started the clock was captured later.
func nextAfterWait(rows []MergeCandidate, now time.Time, policy MergePolicy) (int, time.Time) {
	if rows[0].State == ResultReady || policy.HeadWait <= 0 {
		return -1, time.Time{}
	}
	ready := slices.IndexFunc(rows, func(row MergeCandidate) bool { return row.State == ResultReady })
	if ready < 0 {
		return -1, time.Time{}
	}
	var since time.Time
	for _, row := range rows[ready:] {
		if row.State == ResultReady {
			since = earlierTime(since, row.ReadyAt)
		}
	}
	if since.IsZero() {
		return -1, time.Time{}
	}
	return afterWait(rows, ready, ready, since, now, policy, false)
}

// backend/utils/batch_pipeline/merge.py:685-730,1275-1286: when the oldest
// ordinary result was held, the first ready fresh result needs its own clock.
func freshAfterBacklog(rows []MergeCandidate, now time.Time, wait time.Duration) (int, time.Time) {
	pick := slices.IndexFunc(rows, func(row MergeCandidate) bool {
		return row.Unit.FreshCapture && row.State == ResultReady
	})
	if pick < 0 || !canCommit(rows[pick], false, false) || rows[pick].ReadyAt.IsZero() {
		return -1, time.Time{}
	}
	due := rows[pick].ReadyAt.Add(wait)
	if now.Before(due) {
		return -1, due
	}
	return pick, time.Time{}
}

// backend/utils/batch_pipeline/merge.py:619-626,1242-1258: arm the exact end
// of the wait unless it has expired or all captures ahead are provably gone.
func afterWait(rows []MergeCandidate, ready, earlier int, since, now time.Time, policy MergePolicy, fresh bool) (int, time.Time) {
	if policy.HeadWait <= 0 {
		return -1, time.Time{}
	}
	var due time.Time
	if !since.IsZero() {
		due = since.Add(policy.HeadWait)
		if !now.Before(due) {
			return ready, time.Time{}
		}
	}
	// backend/utils/batch_pipeline/merge.py:42,85,161-169,221-239,401-414,832-846.
	if policy.GoneHeadSkip && earlier < 32 && allGone(rows[:ready], now, policy.HeadWait, fresh) {
		return ready, due
	}
	return -1, due
}

func allGone(ahead []MergeCandidate, now time.Time, wait time.Duration, freshOnly bool) bool {
	for _, row := range ahead {
		if (!freshOnly || row.Unit.FreshCapture) && !gone(row, now, wait) {
			return false
		}
	}
	return true
}

// backend/utils/batch_pipeline/merge.py:174-218: age alone is insufficient.
// A recent retry/redrive, a live lease or a privacy fence still keeps its place.
func gone(row MergeCandidate, now time.Time, wait time.Duration) bool {
	// MERGE_GONE_HEAD_SECONDS in backend/config/batch_pipeline.py:1155.
	const age = 24 * time.Hour
	switch row.State {
	case Dead:
		return true
	case Pending:
		if !pendingClockAllowsSkip(row, now, wait, age) {
			return false
		}
		if row.LeaseUntil.IsZero() && row.Unit.Route != Provider && row.AvailableAt.Sub(now) > wait {
			return true
		}
	case Held:
		if row.Unit.Route != Provider || row.AvailableAt.IsZero() || row.AvailableAt.Sub(now) <= wait {
			return false
		}
	case Binding, ResultReady, Committed, ExpiredUnfunded, Fenced:
		return false
	}
	// A recovery in flight has no equivalent gone proof in the bounded snapshot.
	return !row.RecoveryPending && !row.HeadSince.IsZero() && now.Sub(row.HeadSince) >= age
}

// backend/utils/batch_pipeline/merge.py:174-187,209-215.
func pendingClockAllowsSkip(row MergeCandidate, now time.Time, wait, age time.Duration) bool {
	switch {
	case !row.LeaseUntil.IsZero():
		return now.Sub(row.LeaseUntil) >= age
	case row.Unit.Route == Provider:
		return row.AvailableAt.IsZero() || now.Sub(row.AvailableAt) >= age
	default:
		return !row.AvailableAt.IsZero() && (row.AvailableAt.Sub(now) > wait || now.Sub(row.AvailableAt) >= age)
	}
}

func earlierTime(a, b time.Time) time.Time {
	if a.IsZero() || !b.IsZero() && b.Before(a) {
		return b
	}
	return a
}
