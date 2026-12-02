package finalizationdocs

import (
	"context"
	"math"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const interruptedNotesField = "interrupted_notes_receipt"

func (s Store) TransferInterruptedNotes(ctx context.Context, a queue.Admitting, intent finalization.Intent,
	queueEpoch int64, receipt finalization.NotesReceipt, confirm finalization.CommittedNotesLookup,
) error {
	if !intent.FoldedSync() || intent.OwnerEpoch == math.MaxInt64 || a.Tenant() != intent.Ref.Owner {
		return finalization.ErrInvalid
	}
	fields := document{
		"protocol": int64(2), "job_id": receipt.JobID, "input_revision": receipt.InputRevision,
		"operation_id": receipt.OperationID,
	}
	transferred := false
	check := func(write bool) error {
		return s.foldedAdmissionTxn(ctx, a, intent.Ref, "interrupted-handback", func(tx *docstore.Tx, ref docstore.Ref, row document) error {
			custody := field[map[string]any](row, foldedCustodyField)
			if field[bool](row, "deleted") || field[bool](row, "is_deleted") ||
				field[string](row, "finalization_job_id") != intent.JobID ||
				field[int64](row, "finalization_revision") != intent.Revision {
				return finalization.ErrStale
			}
			transferred = field[string](row, "finalization_engine") == "python" &&
				field[int64](row, "finalization_owner_epoch") == intent.OwnerEpoch+1 &&
				exactNotesReceipt(field[map[string]any](custody, interruptedNotesField), receipt)
			if transferred {
				return nil
			}
			if !matchesFoldedJob(intent, row, custody) {
				return finalization.ErrStale
			}
			fanout := field[string](custody, "fanout_status")
			if terminal(custody) != finalization.TerminalDeadLetter ||
				field[int64](custody, queueEpochField) != queueEpoch ||
				(fanout != "" && fanout != "pending") ||
				field[int64](row, finalization.SyncMinimumRevisionField) >= receipt.InputRevision ||
				field[int64](row, "go_sync_inline_fanout_revision") >= receipt.InputRevision ||
				field[int64](row, "sync_content_revision") < receipt.InputRevision ||
				!settledReceipts(custody) {
				return queue.ErrState
			}
			if !write {
				return nil
			}
			return tx.Update(ref, document{
				"finalization_engine": "python", "finalization_owner_epoch": intent.OwnerEpoch + 1,
				foldedCustodyField + "." + interruptedNotesField: fields,
			})
		})
	}
	if err := check(false); err != nil || transferred {
		return err
	}
	if err := confirm(ctx, a, receipt); err != nil {
		return err
	}
	return check(true)
}

func exactNotesReceipt(row document, receipt finalization.NotesReceipt) bool {
	return field[int64](row, "protocol") == 2 && field[string](row, "job_id") == receipt.JobID &&
		field[int64](row, "input_revision") == receipt.InputRevision && field[string](row, "operation_id") == receipt.OperationID
}
