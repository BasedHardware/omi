package pushdrecord

import (
	"context"
	"maps"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Standalone fallback when the combined seal and ledger transaction fails.
func (s Store) observeLedger(ctx context.Context, event Observation) {
	if s.Config.LedgerTTL <= 0 {
		return
	}
	ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	err := s.transaction(ctx, event.UID, event.CID, func(tx *docstore.Tx, _ docstore.Ref, fields row, _ int64) error {
		if fields == nil {
			return nil
		}
		return s.writeLedger(tx, event)
	})
	if err != nil && s.Config.ObserveLedgerFailure != nil {
		s.Config.ObserveLedgerFailure()
	}
}

// Call after all seal reads and before staging any conversation or wake writes.
func (s Store) writeLedger(tx *docstore.Tx, event Observation) error {
	_, profile, err := readRow(tx, "users", event.UID)
	if err != nil || profile == nil {
		return err
	}
	ref, current, err := readRow(tx, "users", event.UID, "pipeline_ledger", event.CID)
	if err != nil {
		return err
	}
	next := ledgerTransition(current, event, s.Clock.Now(), s.Config.LedgerTTL)
	if next == nil {
		return nil
	}
	return tx.Set(ref, next)
}

func ledgerTransition(current row, event Observation, stamp time.Time, ttl time.Duration) row {
	revision := ledgerField[int64](current, "revision")
	previous := ledgerField[string](current, "stage")
	failed := event.Outcome == UploadFailed
	if revision >= event.Revision || !canAdvanceLedger(previous, truthy(current["terminal"]), failed) {
		return nil
	}
	now := epoch(stamp)
	stage, deadline := "sealed", any(now+3600)
	if failed {
		stage, deadline = "failed:upload_failed", nil
	} else {
		ttl = 7 * 24 * time.Hour
	}
	next := maps.Clone(current)
	if next == nil {
		next = row{}
	}
	entry := row{"stage": stage, "at": now, "revision": event.Revision}
	if failed {
		maps.Copy(entry, row{"reason": "upload_failed", "end_type": "unknown", "end_at": event.At})
		maps.Copy(next, row{"reason": "upload_failed", "terminal_reason": stage, "end_type": "unknown", "end_at": event.At})
	}
	history := ledgerField[[]any](current, "transitions")
	history = append(history[max(0, len(history)-15):], entry)
	maps.Copy(next, row{
		"schema_version": 1, "owner_key": digest(event.UID)[:16], "stage": stage, "entered_at": now,
		"deadline_at": deadline, "attempt": int64(number(current["attempt"])) + 1, "updated_at": now,
		"revision": event.Revision, "terminal": failed, "transitions": history, "expires_at": stamp.Add(ttl).UTC(),
	})
	for _, field := range []string{"reason", "terminal_reason", "end_at", "end_observed_at", "last_speech_at",
		"quiet_due_at", "speech_seconds", "has_speech", "home_ready_at", "episode_done_at"} {
		setDefault(next, field, nil)
	}
	for _, field := range []string{"admitted_at", "created_at"} {
		if !truthy(next[field]) {
			next[field] = now
		}
	}
	setDefault(next, "end_type", "unknown")
	setDefault(next, "speech_basis", "unknown")
	return next
}

func ledgerField[T any](fields row, name string) T {
	if value, ok := fields[name].(T); ok {
		return value
	}
	var zero T
	return zero
}

func canAdvanceLedger(previous string, terminal, failed bool) bool {
	if strings.HasPrefix(previous, "failed:") {
		return !failed
	}
	switch previous {
	case "done", "noise", "no_speech":
		return false
	case "transcribed", "noted":
		return !terminal && failed
	default:
		return !terminal
	}
}
