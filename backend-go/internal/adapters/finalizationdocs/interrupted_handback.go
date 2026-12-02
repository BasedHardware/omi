package finalizationdocs

import (
	"context"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const interruptedNotesField = "interrupted_notes_receipt"

// TransferInterruptedNotes offers an already settled Go completion to a durable Python job.
func (s Store) TransferInterruptedNotes(ctx context.Context, a queue.Admitting, intent finalization.Intent,
	queueEpoch int64, receipt finalization.NotesReceipt, confirm finalization.CommittedNotesLookup,
) error {
	if !intent.FoldedSync() || intent.OwnerEpoch == math.MaxInt64 || a.Tenant() != intent.Ref.Owner {
		return finalization.ErrInvalid
	}
	transferred, err := s.checkInterruptedNotes(ctx, a, intent, queueEpoch, receipt, false)
	if err != nil || transferred {
		return err
	}
	if confirmErr := confirm(ctx, a, receipt); confirmErr != nil {
		return confirmErr
	}
	_, err = s.checkInterruptedNotes(ctx, a, intent, queueEpoch, receipt, true)
	return err
}

func (s Store) checkInterruptedNotes(ctx context.Context, a queue.Admitting, intent finalization.Intent,
	queueEpoch int64, receipt finalization.NotesReceipt, write bool,
) (bool, error) {
	var transferred bool
	err := s.foldedAdmissionTxn(ctx, a, intent.Ref, "interrupted-handback", func(tx *docstore.Tx, ref docstore.Ref, row document) error {
		var stateErr error
		transferred, stateErr = interruptedHandbackState(row, intent, queueEpoch, receipt)
		if stateErr != nil || transferred || !write {
			return stateErr
		}
		return s.stageInterruptedResume(tx, ref, row, intent, receipt)
	})
	return transferred, err
}

func interruptedHandbackState(row document, intent finalization.Intent, queueEpoch int64, receipt finalization.NotesReceipt) (bool, error) {
	custody := field[map[string]any](row, foldedCustodyField)
	if field[bool](row, "deleted") || field[bool](row, "is_deleted") ||
		field[string](row, "finalization_job_id") != intent.JobID ||
		field[int64](row, "finalization_revision") != intent.Revision {
		return false, finalization.ErrStale
	}
	if field[string](row, "finalization_engine") == "python" &&
		field[int64](row, "finalization_owner_epoch") == intent.OwnerEpoch+1 &&
		exactNotesReceipt(field[map[string]any](custody, interruptedNotesField), receipt) {
		return true, nil
	}
	if !matchesFoldedJob(intent, row, custody) {
		return false, finalization.ErrStale
	}
	fanout := field[string](custody, "fanout_status")
	if terminal(custody) != finalization.TerminalDeadLetter ||
		field[int64](custody, queueEpochField) != queueEpoch ||
		(fanout != "" && fanout != "pending") ||
		field[int64](row, finalization.SyncMinimumRevisionField) >= receipt.InputRevision ||
		field[int64](row, "go_sync_inline_fanout_revision") >= receipt.InputRevision ||
		field[int64](row, "sync_content_revision") < receipt.InputRevision ||
		!settledReceipts(custody) {
		return false, queue.ErrState
	}
	return false, nil
}

func (s Store) stageInterruptedResume(tx *docstore.Tx, ref docstore.Ref, row document, intent finalization.Intent, receipt finalization.NotesReceipt) error {
	jobRef, err := docstore.Doc(jobs, intent.JobID)
	if err != nil {
		return err
	}
	created := field[time.Time](field[map[string]any](row, foldedCustodyField), "created_at")
	if created.IsZero() {
		return finalization.ErrStale
	}
	now := s.Clock.Now().UTC()
	fields := document{
		"protocol": int64(2), "job_id": receipt.JobID, "input_revision": receipt.InputRevision, "operation_id": receipt.OperationID,
	}
	// The existing Python reconciler dispatches this continuation with the
	// original job ID. Create it in the same commit as the owner change.
	resume := document{
		"schema_version": int64(1), "uid": intent.Ref.Owner, "conversation_id": intent.Ref.ID,
		"finalization_revision": intent.Revision, "finalization_engine": "python",
		"finalization_owner_epoch": intent.OwnerEpoch + 1, "notes_gateway_protocol": int64(2),
		interruptedNotesField: fields, "processing_trigger": string(intent.Trigger),
		"status": queued, "fanout_status": "pending", "dispatch_generation": int64(1),
		"created_at": created, "updated_at": now, "reconcile_after_at": now,
		"projection_generation": projectionGeneration, "projection_shard": projectionShard(intent.JobID),
	}
	if err := addProjection(tx, resume, map[string]int64{"accepted": 1, queued: 1}); err != nil {
		return err
	}
	if err := tx.Create(jobRef, resume); err != nil {
		return err
	}
	return tx.Update(ref, document{
		"finalization_engine": "python", "finalization_owner_epoch": intent.OwnerEpoch + 1,
		"finalization_status": queued, foldedCustodyField + "." + interruptedNotesField: fields,
	})
}

func exactNotesReceipt(row document, receipt finalization.NotesReceipt) bool {
	return field[int64](row, "protocol") == 2 && field[string](row, "job_id") == receipt.JobID &&
		field[int64](row, "input_revision") == receipt.InputRevision && field[string](row, "operation_id") == receipt.OperationID
}
