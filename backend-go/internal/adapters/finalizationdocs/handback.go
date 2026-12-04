package finalizationdocs

import (
	"context"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const handbackRevision = "handed_back_sync_revision"

// HandbackFoldedSync gives Python custody of a completed folded job.
func (s Store) HandbackFoldedSync(ctx context.Context, a queue.Admitting, intent finalization.Intent) error {
	if !intent.FoldedSync() || intent.OwnerEpoch == math.MaxInt64 {
		return finalization.ErrInvalid
	}
	return s.foldedAdmissionTxn(docstore.WithCaller(ctx, docstore.HandbackSync), a, intent.Ref, "handback", func(tx *docstore.Tx, ref docstore.Ref, row document, _ time.Time) error {
		job := field[map[string]any](row, foldedCustodyField)
		if field[bool](row, "deleted") || field[bool](row, "is_deleted") ||
			field[string](row, "finalization_job_id") != intent.JobID ||
			field[int64](row, "finalization_revision") != intent.Revision {
			return finalization.ErrStale
		}
		if field[string](row, "finalization_engine") == "python" &&
			field[int64](row, "finalization_owner_epoch") == intent.OwnerEpoch+1 &&
			field[int64](job, handbackRevision) > 0 && field[string](job, "job_id") == intent.JobID {
			return nil
		}
		if !matchesFoldedJob(intent, row, job) || terminal(job) != finalization.TerminalComplete ||
			field[string](job, "fanout_status") != completed {
			return finalization.ErrStale
		}
		revision := field[int64](job, "go_fanout_sync_revision")
		if field[string](row, "status") != "completed" || revision <= 0 ||
			revision > field[int64](row, "sync_content_revision") || row["transcript_correction_overlay"] != nil ||
			field[bool](row, "has_transcript_corrections") || !settledReceipts(job) {
			return queue.ErrState
		}
		return tx.Update(ref, document{
			"finalization_engine": "python", "finalization_owner_epoch": intent.OwnerEpoch + 1,
			foldedCustodyField + "." + handbackRevision: revision,
		})
	})
}

func settledReceipts(job document) bool {
	raw := job["go_sync_reference_operations"]
	if raw == nil {
		return true
	}
	receipts, ok := raw.(map[string]any)
	if !ok || len(receipts) > 16 {
		return false
	}
	for _, receipt := range receipts {
		if receipt != "settled" {
			return false
		}
	}
	return true
}
