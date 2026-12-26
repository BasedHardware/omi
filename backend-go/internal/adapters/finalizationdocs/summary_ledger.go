package finalizationdocs

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"math"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const noiseStage = "noise"

func summaryLedgerRevision(job, row document) int64 {
	revision := field[int64](row, "sync_content_revision")
	if revision <= 0 || field[string](job, "fanout_status") != completed ||
		field[string](row, "status") != completed || field[int64](job, "go_fanout_sync_revision") != revision {
		return 0
	}
	decision := field[map[string]any](row, "relevance_decision")
	if !summaryLedgerClock(job, row).IsZero() ||
		(ownsSyncMinimum(row) && field[bool](row, finalization.SyncMinimumDiscardedField) &&
			field[bool](row, "discarded") && field[bool](row, "summary_discard_receipted") &&
			!field[bool](row, "summary_output_present") && field[string](decision, "reason") == "empty_transcript") {
		return revision
	}
	return 0
}

func summaryLedgerClock(job, row document) time.Time {
	stamp := field[time.Time](row, "notes_written_at")
	// A refresh retains the first receipt. Recover its clock from the
	// write that actually created it when that revision is still current.
	if proof, exists := summaryLedgerSource(job, row); exists {
		stamp = field[time.Time](proof, "notes_written_at")
	}
	if stamp.IsZero() || field[bool](row, "discarded") || !field[bool](row, "summary_output_present") ||
		field[float64](row, "summary_completed_at") != float64(stamp.UnixMicro())/1e6 {
		return time.Time{}
	}
	return stamp
}

// Observe the committed receipt in a separate transaction so a ledger
// failure cannot change the finalization outcome. Reconciliation can retry
// this write if the worker stops between the two commits.
func (s Store) observeSummaryLedger(ctx context.Context, g queue.Guarded, claim finalization.Claim, syncRevision int64, afterNotes bool) bool {
	if s.SummaryLedgerTTL == 0 || syncRevision == 0 {
		return false
	}
	var observed bool
	err := s.withJob(ctx, g, claim, "summary_ledger", func(tx *docstore.Tx, _ jobTarget, job document, _ time.Time, bound boundReader) error {
		observed = false
		source := bound()
		receipt := summaryLedgerClock(job, source.row)
		if !observesSummaryLedger(job, source.row, claim, syncRevision, receipt, afterNotes) {
			return nil
		}
		revision := summaryLedgerSourceRevision(job, source, claim, syncRevision, receipt)
		if revision <= 0 {
			return nil
		}
		ref, pathErr := docstore.Doc("users", claim.Intent.Ref.Owner, "pipeline_ledger", claim.Intent.Ref.ID)
		if pathErr != nil {
			return pathErr
		}
		var current document
		if _, readErr := tx.Get(ref, &current); readErr != nil {
			return readErr
		}
		var next document
		if !receipt.IsZero() {
			next = planRichSummaryLedger(current, claim.Intent.Ref.Owner, revision, s.Clock.Now, s.SummaryLedgerTTL)
		} else {
			next = planNoiseLedger(current, claim.Intent.Ref.Owner, revision, s.Clock.Now().UTC(), s.SummaryLedgerTTL)
		}
		observed = true
		if next == nil {
			return nil
		}
		return tx.Set(ref, next)
	})
	if err != nil && !errors.Is(err, finalization.ErrStale) && !errors.Is(err, docstore.ErrOwnerDeleting) &&
		!errors.Is(err, queue.ErrLease) && s.ObserveSummaryLedgerFailure != nil {
		s.ObserveSummaryLedgerFailure()
	}
	return err == nil && observed
}

func summaryLedgerSourceRevision(job document, source boundSnapshot, claim finalization.Claim, syncRevision int64, receipt time.Time) int64 {
	proof, exists := summaryLedgerSource(job, source.row)
	if !exists {
		// Preserve reconciliation for receipts already stored by an older
		// worker. A new receipt carries its real pre-write source version.
		if !receipt.IsZero() {
			return receipt.UnixMicro()
		}
		return source.version.UnixMicro()
	}
	revision := field[int64](proof, "source_revision")
	if field[int64](proof, "sync_content_revision") != syncRevision ||
		field[string](proof, "job_id") != claim.Intent.JobID ||
		field[int64](proof, "finalization_revision") != claim.Intent.Revision ||
		revision > source.version.UnixMicro() {
		return 0
	}
	return revision
}

func summaryLedgerSource(job, row document) (document, bool) {
	raw, exists := row["go_summary_ledger_source"]
	if row[foldedCustodyField] != nil {
		raw, exists = job["summary_ledger_source"]
	}
	proof, ok := raw.(map[string]any)
	if !ok {
		return nil, exists
	}
	return proof, true
}

func observesSummaryLedger(job, row document, claim finalization.Claim, revision int64, receipt time.Time, afterNotes bool) bool {
	if afterNotes {
		return owns(job, claim) && !receipt.IsZero() && field[string](row, "status") == completed &&
			field[int64](row, "sync_content_revision") == revision
	}
	state := terminal(job)
	return (state == finalization.TerminalComplete || (state == finalization.TerminalDeliveryDropped && !receipt.IsZero())) &&
		summaryLedgerRevision(job, row) == revision
}

func planRichSummaryLedger(current document, owner string, revision int64, now func() time.Time, ttl time.Duration) document {
	previousRevision := field[int64](current, "revision")
	// The source revision applies to noted. On a duplicate or stale first
	// hop, Python still attempts done from the ledger's current revision.
	if revision > previousRevision {
		if strings.HasPrefix(field[string](current, "stage"), "failed:") {
			return nil
		}
		current = ledgerTransition(current, owner, "noted", revision, now().UTC(), ttl)
	}
	if ledgerTerminal(current) {
		return nil
	}
	return ledgerTransition(current, owner, "done", field[int64](current, "revision")+1, now().UTC(), ttl)
}

// This is the noise transition from database/pipeline_ledger.py. Its
// terminal cannot reopen another terminal, even at a higher source revision.
func planNoiseLedger(current document, owner string, revision int64, now time.Time, ttl time.Duration) document {
	if field[int64](current, "revision") >= revision || ledgerTerminal(current) {
		return nil
	}
	return ledgerTransition(current, owner, noiseStage, revision, now, ttl)
}

func ledgerTerminal(row document) bool {
	stage := field[string](row, "stage")
	return field[bool](row, "terminal") || stage == "done" || stage == "no_speech" ||
		stage == noiseStage || strings.HasPrefix(stage, "failed:")
}

func ledgerTransition(current document, owner, stage string, revision int64, now time.Time, ttl time.Duration) document {
	stamp := epochSeconds(now)
	digest := sha256.Sum256([]byte(owner))
	history := field[[]any](current, "transitions")
	history = history[max(0, len(history)-15):]
	hop := document{"stage": stage, "at": stamp, "revision": revision}
	terminal := stage != "noted"
	if !terminal {
		ttl = 7 * 24 * time.Hour
	}
	speechSeconds := ledgerEpoch(current["speech_seconds"])
	if seconds, ok := speechSeconds.(float64); ok && seconds < 0 {
		speechSeconds = nil
	}
	next := document{
		"schema_version": 1, "owner_key": hex.EncodeToString(digest[:8]),
		"stage": stage, "entered_at": stamp, "deadline_at": nil,
		"attempt": field[int64](current, "attempt") + 1, "reason": current["reason"],
		"end_type": ledgerLabel(current, "end_type", "user_initiated", "jev_initiated", "silence_backstop"),
		"end_at":   ledgerEpoch(current["end_at"]), "last_speech_at": ledgerEpoch(current["last_speech_at"]),
		"end_observed_at": ledgerEpoch(current["end_observed_at"]), "quiet_due_at": ledgerEpoch(current["quiet_due_at"]),
		"admitted_at": ledgerTime(current["admitted_at"], stamp), "created_at": ledgerTime(current["created_at"], stamp),
		"updated_at": stamp, "revision": revision, "terminal": terminal, "terminal_reason": current["terminal_reason"],
		"speech_seconds": speechSeconds, "has_speech": current["has_speech"],
		"speech_basis":  ledgerLabel(current, "speech_basis", "vad", "transcript"),
		"home_ready_at": ledgerEpoch(current["home_ready_at"]), "episode_done_at": ledgerEpoch(current["episode_done_at"]),
		"expires_at": ledgerExpiry(stamp, ttl),
	}
	if stage == noiseStage {
		next["reason"], hop["reason"] = stage, stage
	}
	if terminal {
		next["terminal_reason"] = stage
	}
	switch stage {
	case "noted":
		next["home_ready_at"], next["deadline_at"] = stamp, stamp+1800
	case "done":
		next["episode_done_at"] = stamp
	}
	next["transitions"] = append(append([]any(nil), history...), hop)
	return next
}

func epochSeconds(stamp time.Time) float64 {
	return float64(stamp.Unix()) + float64(stamp.Nanosecond())/1e9
}

// Older ledger rows can contain Firestore timestamps where plan_advance now
// emits numeric epochs. Match Python's conversion when carrying them forward.
func ledgerEpoch(value any) any {
	switch stamp := value.(type) {
	case time.Time:
		return epochSeconds(stamp)
	case int64:
		return float64(stamp)
	case float64:
		if !math.IsNaN(stamp) && !math.IsInf(stamp, 0) {
			return stamp
		}
	}
	return nil
}

// Python's datetime.fromtimestamp rounds the epoch plus TTL to microseconds
// before Firestore encodes the timestamp.
func ledgerExpiry(stamp float64, ttl time.Duration) time.Time {
	seconds, fraction := math.Modf(stamp + ttl.Seconds())
	micros := int64(math.RoundToEven(fraction * 1e6))
	return time.Unix(int64(seconds), micros*int64(time.Microsecond)).UTC()
}

func ledgerLabel(row document, key string, known ...string) string {
	value := field[string](row, key)
	for _, label := range known {
		if value == label {
			return label
		}
	}
	return "unknown"
}

func ledgerTime(value any, fallback float64) any {
	switch value {
	case nil, float64(0), int64(0):
		return fallback
	default:
		return value
	}
}
