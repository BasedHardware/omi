package finalizationdocs

import (
	"context"
	"fmt"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// ClaimFanout checks the accepted epoch and current completed conversation in the
// same transaction as the fanout claim. A committed fanout is replayable.
func (s Store) ClaimFanout(ctx context.Context, g queue.Guarded, claim finalization.Claim) (finalization.Fanout, error) {
	var fanout finalization.Fanout
	err := s.withJob(ctx, g, claim, "fanout_claim", func(tx *docstore.Tx, ref jobTarget, job document, now time.Time, bound boundReader) error {
		var readErr error
		fanout, readErr = claimFanout(tx, ref, job, claim, now, bound)
		return readErr
	})
	if err != nil {
		return finalization.Fanout{}, err
	}
	return fanout, nil
}

func claimFanout(tx *docstore.Tx, ref jobTarget, job document, claim finalization.Claim, now time.Time, bound boundReader) (finalization.Fanout, error) {
	if field[string](job, "fanout_status") == completed {
		return finalization.Fanout{State: finalization.FanoutCommitted}, nil
	}
	if !owns(job, claim) {
		return finalization.Fanout{}, queue.ErrLease
	}
	binding := bound()
	if binding.err != nil {
		return finalization.Fanout{}, binding.err
	}
	row := binding.row
	if field[string](row, "status") != string(rules.Completed) {
		return finalization.Fanout{State: finalization.FanoutStale}, closeJob(tx, ref, job, finalization.TerminalStale, "", now)
	}
	return stageFanout(tx, ref, job, claim, now, fanoutSnapshot(row))
}

// ApplyAndClaimFanout stages finalization and its fanout intent under the
// same lease and source checks.
func (s Store) ApplyAndClaimFanout(ctx context.Context, g queue.Guarded, claim finalization.Claim, inline, suppressEffects bool,
	apply func(*docstore.Tx, map[string]any) (bool, error),
) (finalization.Fanout, error) {
	if !s.SyncOnly {
		return finalization.Fanout{}, finalization.ErrInvalid
	}
	var fanout finalization.Fanout
	var homeReady bool
	err := s.withJob(ctx, g, claim, "fanout_apply", func(tx *docstore.Tx, ref jobTarget, job document, now time.Time, bound boundReader) error {
		if !owns(job, claim) || field[string](job, "fanout_status") == completed {
			return queue.ErrLease
		}
		row := bound().row // withJob already checked the exact bound source.
		var applyErr error
		homeReady, applyErr = apply(tx, row)
		if applyErr != nil {
			return applyErr
		}
		snapshot := fanoutSnapshot(row)
		snapshot.NoDerivedEffects = snapshot.NoDerivedEffects || suppressEffects
		if inline {
			fanout = finalization.Fanout{
				State: finalization.FanoutAcquired, Key: fanoutKey(job, claim), Conversation: snapshot,
			}
			return nil
		}
		var stageErr error
		fanout, stageErr = stageFanout(tx, ref, job, claim, now, snapshot)
		return stageErr
	})
	if err == nil && homeReady {
		// Python observes the first durable notes receipt immediately after its
		// commit, before effects. Keep the observation best effort and fenced.
		fanout.SummaryLedgerObserved = s.observeSummaryLedger(ctx, g, claim, fanout.Conversation.SyncRevision, true)
	}
	return fanout, err
}

// SettleEmptyDiscard commits the folded discard and closes its job together.
// Empty transcripts have no outbound effects to settle between those writes.
func (s Store) SettleEmptyDiscard(ctx context.Context, g queue.Guarded, claim finalization.Claim,
	apply func(*docstore.Tx, map[string]any) error,
) (finalization.Fanout, error) {
	if !s.SyncOnly || !claim.Intent.FoldedSync() {
		return finalization.Fanout{}, finalization.ErrInvalid
	}
	var revision int64
	err := s.withFoldedJob(ctx, g, claim, "fanout_apply", func(tx *docstore.Tx, ref jobTarget, job document, now time.Time, bound boundReader) error {
		if !owns(job, claim) || field[string](job, "fanout_status") == completed {
			return queue.ErrLease
		}
		row := bound().row
		revision = field[int64](row, "sync_content_revision")
		if err := apply(tx, row); err != nil {
			return err
		}
		_, err := settleSyncFanout(tx, ref, job, claim, revision, false, now)
		return err
	})
	if err != nil {
		return finalization.Fanout{}, err
	}
	s.observeSummaryLedger(ctx, g, claim, revision, false)
	return finalization.Fanout{State: finalization.FanoutSettled}, nil
}

func stageFanout(tx *docstore.Tx, ref jobTarget, job document, claim finalization.Claim, now time.Time, snapshot finalization.Conversation) (finalization.Fanout, error) {
	key := fanoutKey(job, claim)
	if err := ref.update(tx, document{
		"fanout_status": leased, "fanout_key": key, "fanout_started_at": now,
		"fanout_lease_epoch": field[int64](job, "lease_epoch"), "go_fanout_sync_revision": snapshot.SyncRevision,
		"updated_at": now,
	}); err != nil {
		return finalization.Fanout{}, err
	}
	return finalization.Fanout{State: finalization.FanoutAcquired, Key: key, Conversation: snapshot}, nil
}

func fanoutKey(job document, claim finalization.Claim) string {
	key := field[string](job, "fanout_key")
	if key == "" {
		key = fmt.Sprintf("conversation:%s:finalization:%d", claim.Intent.Ref.ID, claim.Intent.Revision)
	}
	return key
}

func ownsSyncMinimum(row document) bool {
	revision := field[int64](row, "sync_content_revision")
	return revision > 0 && field[string](row, "finalization_engine") == "go" &&
		field[int64](row, finalization.SyncMinimumRevisionField) == revision
}

func suppressMinimumEffects(row document) bool {
	if !ownsSyncMinimum(row) {
		return false
	}
	decision := field[map[string]any](row, "relevance_decision")
	return field[bool](row, finalization.SyncMinimumDiscardedField) || field[string](decision, "reason") != "content_below_floor"
}

func fanoutSnapshot(row document) finalization.Conversation {
	structured := field[map[string]any](row, "structured")
	return finalization.Conversation{
		Status: rules.Completed, JobID: field[string](row, "finalization_job_id"),
		Revision: field[int64](row, "finalization_revision"), SyncRevision: field[int64](row, "sync_content_revision"),
		AppPlatform: field[string](row, "client_platform"), RecordingLayer: field[bool](row, "recording") || field[bool](row, "v3_derived"),
		Historical:       field[string](row, "processing_tier") == "historical",
		NoDerivedEffects: field[bool](row, "terminal_no_derived_effects") || suppressMinimumEffects(row),
		UntrustedCapture: field[string](row, "capture_time_trust") == "untrusted",
		Notes:            finalization.Notes{Title: field[string](structured, "title"), Overview: field[string](structured, "overview")},
	}
}

// CompleteFanout commits only a claim owned by the current lease and only while
// the conversation remains bound, completed and undiscarded.
func (s Store) CompleteFanout(ctx context.Context, g queue.Guarded, claim finalization.Claim, dropped, summaryLedgerObserved bool) (finalization.TerminalState, error) {
	state := finalization.TerminalPending
	var ledgerRevision int64
	err := s.withJob(ctx, g, claim, "fanout_complete", func(tx *docstore.Tx, ref jobTarget, job document, now time.Time, bound boundReader) error {
		state = finalization.TerminalPending
		ledgerRevision = 0
		if !owns(job, claim) {
			return queue.ErrLease
		}
		snapshot := bound()
		if snapshot.err != nil {
			return snapshot.err
		}
		row := snapshot.row
		if field[string](row, "status") != string(rules.Completed) {
			return finalization.ErrStale
		}
		if err := validateFanoutCompletion(job, row, claim, s.SyncOnly); err != nil {
			return err
		}
		if field[string](job, "fanout_status") == completed {
			return nil
		}
		if !s.SyncOnly {
			return ref.update(tx, document{
				"fanout_status": completed, "fanout_completed_at": now, "updated_at": now,
				"go_delivery_dropped": dropped,
			})
		}
		// Sync has already settled its reference effects receipt.
		// Commit fanout and job closure together under this same live binding.
		var settleErr error
		state, settleErr = settleSyncFanout(tx, ref, job, claim, field[int64](row, "sync_content_revision"), dropped, now)
		ledgerRevision = summaryLedgerRevision(job, row)
		return settleErr
	})
	if err == nil && !summaryLedgerObserved {
		s.observeSummaryLedger(ctx, g, claim, ledgerRevision, false)
	}
	return state, err
}

func settleSyncFanout(tx *docstore.Tx, ref jobTarget, job document, claim finalization.Claim, revision int64, dropped bool, now time.Time) (finalization.TerminalState, error) {
	job["fanout_status"], job["fanout_completed_at"] = completed, now
	job["go_delivery_dropped"] = dropped
	job["fanout_key"] = fanoutKey(job, claim)
	job["fanout_lease_epoch"] = field[int64](job, "lease_epoch")
	job["go_fanout_sync_revision"] = revision
	state := success(job)
	return state, closeJob(tx, ref, job, state, "", now)
}

func validateFanoutCompletion(job, row document, claim finalization.Claim, syncOnly bool) error {
	// A fresh empty discard records the intent on the conversation in its
	// own write. Retried claims take the ordinary job-bound fanout path.
	if syncOnly && ownsSyncMinimum(row) && field[bool](row, finalization.SyncMinimumDiscardedField) &&
		field[int64](row, finalization.EmptyDiscardFanoutEpochField) == claim.Epoch {
		return nil
	}
	if syncOnly && field[int64](row, "go_sync_inline_fanout_epoch") == claim.Epoch {
		if field[int64](row, "go_sync_inline_fanout_revision") != field[int64](row, "sync_content_revision") {
			return changed()
		}
		return nil
	}
	if field[int64](job, "fanout_lease_epoch") != field[int64](job, "lease_epoch") {
		return queue.ErrLease
	}
	switch field[string](job, "fanout_status") {
	case completed:
		return nil
	case leased:
		if field[int64](job, "go_fanout_sync_revision") == field[int64](row, "sync_content_revision") {
			return nil
		}
		return changed()
	default:
		return finalization.ErrInvalid
	}
}

func owns(job document, claim finalization.Claim) bool {
	return field[string](job, "status") == leased && field[int64](job, queueEpochField) == claim.Epoch &&
		field[int64](job, wireEpochField) == field[int64](job, "lease_epoch")
}

func boundConversation(tx *docstore.Tx, claim finalization.Claim) boundSnapshot {
	ref, err := conversationRef(claim.Intent.Ref)
	if err != nil {
		return boundSnapshot{err: err}
	}
	var row document
	version, err := tx.GetVersion(ref, &row)
	if err != nil {
		return boundSnapshot{ref: ref, err: err}
	}
	if version.IsZero() {
		return boundSnapshot{ref: ref, missing: true}
	}
	// A missing source cannot own a folded job. Existing sources still
	// enroll the tombstone in the same transaction before any use or write.
	deleted, err := conversationTombstoned(tx, claim.Intent.Ref)
	if err != nil || deleted {
		return boundSnapshot{ref: ref, err: err}
	}
	// Only the exact Go short-clip discard may finish its existing claim.
	ownedDiscard := claim.Intent.Trigger == rules.SyncUpdate && ownsSyncMinimum(row) &&
		field[bool](row, finalization.SyncMinimumDiscardedField)
	id := field[string](row, "finalization_job_id")
	if claim.Intent.FoldedSync() {
		id = foldedJobID(row, field[map[string]any](row, foldedCustodyField))
	}
	if docstore.ConversationDeletionFlag(row) || removed(row) ||
		(field[bool](row, "discarded") && !ownedDiscard) || field[bool](row, "is_locked") || field[string](row, "data_protection_level") == "private" ||
		id != claim.Intent.JobID || field[int64](row, "finalization_revision") != claim.Intent.Revision {
		return boundSnapshot{ref: ref}
	}
	return boundSnapshot{ref: ref, row: row, version: version}
}

// removed is generation_disclosure._removed: text or audio is gone for good. Audio still waiting
// for its purge is not final, so it is left out.
func removed(row document) bool {
	return slices.ContainsFunc(playback.WithdrawalReadFields(), func(name string) bool {
		return name != "v3_audio_purge_pending" && playback.Withdrawn(playback.Doc{name: row[name]})
	})
}

func conversationTombstoned(tx *docstore.Tx, ref finalization.Ref) (bool, error) {
	tombstone, err := docstore.Doc("users", ref.Owner, docstore.ConversationTombstones, ref.ID)
	if err != nil {
		return false, err
	}
	var marker document
	return tx.Get(tombstone, &marker)
}
