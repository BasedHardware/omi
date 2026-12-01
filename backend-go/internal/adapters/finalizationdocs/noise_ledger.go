package finalizationdocs

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const noiseStage = "noise"

func discardLedgerRevision(job, row document) int64 {
	decision := field[map[string]any](row, "relevance_decision")
	revision := field[int64](row, "sync_content_revision")
	if field[string](job, "fanout_status") != completed || field[string](row, "status") != completed ||
		field[int64](job, "go_fanout_sync_revision") != revision ||
		!ownsSyncMinimum(row) || !field[bool](row, finalization.SyncMinimumDiscardedField) ||
		!field[bool](row, "discarded") || !field[bool](row, "summary_discard_receipted") ||
		field[bool](row, "summary_output_present") || field[string](decision, "reason") != "empty_transcript" {
		return 0
	}
	return revision
}

// Observe the committed receipt in a separate transaction so a ledger
// failure cannot change the finalization outcome. Reconciliation can retry
// this write if the worker stops between the two commits.
func (s Store) observeDiscardLedger(ctx context.Context, g queue.Guarded, claim finalization.Claim, syncRevision int64) {
	if s.NoiseLedgerTTL == 0 || syncRevision == 0 {
		return
	}
	err := s.withJob(ctx, g, claim, "discard_ledger", func(tx *docstore.Tx, _ jobTarget, job document, now time.Time, bound boundReader) error {
		source := bound()
		if terminal(job) != finalization.TerminalComplete || discardLedgerRevision(job, source.row) != syncRevision {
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
		next := planNoiseLedger(current, claim.Intent.Ref.Owner, source.version.UnixMicro(), now, s.NoiseLedgerTTL)
		if next == nil {
			return nil
		}
		return tx.Set(ref, next)
	})
	if err != nil && !errors.Is(err, finalization.ErrStale) && !errors.Is(err, docstore.ErrOwnerDeleting) &&
		!errors.Is(err, queue.ErrLease) && s.ObserveNoiseLedgerFailure != nil {
		s.ObserveNoiseLedgerFailure()
	}
}

// This is the noise transition from database/pipeline_ledger.py. Its
// terminal cannot reopen another terminal, even at a higher source revision.
func planNoiseLedger(current document, owner string, revision int64, now time.Time, ttl time.Duration) document {
	previous := field[string](current, "stage")
	if field[int64](current, "revision") >= revision || field[bool](current, "terminal") ||
		previous == "done" || previous == "no_speech" || previous == noiseStage || strings.HasPrefix(previous, "failed:") {
		return nil
	}
	stamp := float64(now.UnixMicro()) / 1e6
	digest := sha256.Sum256([]byte(owner))
	history := field[[]any](current, "transitions")
	history = history[max(0, len(history)-15):]
	transitions := append(append([]any(nil), history...), document{
		"stage": noiseStage, "at": stamp, "revision": revision, "reason": noiseStage,
	})
	return document{
		"schema_version": 1, "owner_key": hex.EncodeToString(digest[:8]),
		"stage": noiseStage, "entered_at": stamp, "deadline_at": nil,
		"attempt": field[int64](current, "attempt") + 1, "reason": noiseStage,
		"end_type": ledgerLabel(current, "end_type", "user_initiated", "jev_initiated", "silence_backstop"),
		"end_at":   current["end_at"], "last_speech_at": current["last_speech_at"],
		"end_observed_at": current["end_observed_at"], "quiet_due_at": current["quiet_due_at"],
		"admitted_at": ledgerTime(current["admitted_at"], stamp), "created_at": ledgerTime(current["created_at"], stamp),
		"updated_at": stamp, "revision": revision, "terminal": true, "terminal_reason": noiseStage,
		"speech_seconds": current["speech_seconds"], "has_speech": current["has_speech"],
		"speech_basis":  ledgerLabel(current, "speech_basis", "vad", "transcript"),
		"home_ready_at": current["home_ready_at"], "episode_done_at": current["episode_done_at"],
		"transitions": transitions, "expires_at": now.Add(ttl),
	}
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
