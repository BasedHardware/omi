package finalizationdocs

import (
	"context"
	"errors"
	"fmt"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

var errFoldedSourceMissing = fmt.Errorf("folded sync source missing: %w", finalization.ErrStale)

const (
	foldedCustodyField = finalization.FoldedCustodyField
	foldedGeneration   = "conversation_v1"
	foldedTxnAttempts  = 3
)

// jobTarget keeps the legacy document and folded field masks separate. A
// folded lifecycle operation can never create or replace a conversation.
type jobTarget struct {
	ref    docstore.Ref
	folded bool
}

func (j jobTarget) update(tx *docstore.Tx, patch document) error {
	if j.folded {
		fields := make(document, len(patch))
		for key, value := range patch {
			fields[foldedCustodyField+"."+key] = value
		}
		return tx.Update(j.ref, fields)
	}
	return tx.Update(j.ref, patch)
}

func (j jobTarget) replace(tx *docstore.Tx, row document) error {
	if j.folded {
		return tx.Update(j.ref, document{foldedCustodyField: row})
	}
	return tx.Set(j.ref, row)
}

func (s Store) withFoldedJob(ctx context.Context, g queue.Guarded, claim finalization.Claim, phase string,
	fn func(*docstore.Tx, jobTarget, document, time.Time, boundReader) error,
) error {
	intent := claim.Intent
	if !s.SyncOnly || claim.Epoch <= 0 || intent.Trigger != rules.SyncUpdate || intent.RequiresBYOK {
		return classify(finalization.ErrInvalid)
	}
	now := s.Clock.Now().UTC()
	attempts, err := s.Docs.FencedLimited(ctx, g, intent.Ref.Owner, foldedTxnAttempts, func(tx *docstore.Tx) error {
		source := boundConversation(tx, claim)
		if source.err != nil {
			return source.err
		}
		ref, row := source.ref, source.row
		job := field[map[string]any](row, foldedCustodyField)
		if job == nil {
			if claim.Initializing {
				return finalization.ErrFoldedUnbound
			}
			if source.missing {
				return errFoldedSourceMissing
			}
			return finalization.ErrStale
		}
		if !matchesFoldedJob(intent, row, job) {
			return finalization.ErrStale
		}
		if gen := dispatchGeneration(job); gen > 1 && field[int64](job, goGeneration) != gen {
			return queue.Classify(errForeignGeneration, queue.Fence(CauseForeignLease))
		}
		bound := func() boundSnapshot { return source }
		return fn(tx, jobTarget{ref: ref, folded: true}, job, now, bound)
	})
	if s.ObserveFoldedAttempts != nil {
		s.ObserveFoldedAttempts(phase, attempts)
	}
	if _, ok := errors.AsType[queue.Classified](err); ok {
		return err
	}
	return classify(err)
}

func matchesFoldedJob(intent finalization.Intent, row, job document) bool {
	if field[string](row, "finalization_engine") != "go" ||
		field[int64](row, "finalization_owner_epoch") != intent.OwnerEpoch ||
		field[string](job, "generation") != foldedGeneration ||
		field[string](job, "job_id") != intent.JobID ||
		field[string](job, "finalization_engine") != "go" ||
		field[int64](job, "finalization_owner_epoch") != intent.OwnerEpoch {
		return false
	}
	legacyFields, err := readIntent(intent.Ref, job, intent.JobID, intent.Revision)
	legacyFields.OwnerEpoch = intent.OwnerEpoch
	legacyFields.SourceRevision = field[int64](job, "source_revision")
	return err == nil && legacyFields == intent
}

// Unreadable sync closes the live binding. Its terminal receipt continues to
// resolve the same job until a redrive reopens it and restores the binding.
func foldedJobID(row, job document) string {
	if _, present := row["finalization_job_id"]; present {
		return field[string](row, "finalization_job_id")
	}
	if field[string](row, "status") == string(rules.Completed) &&
		field[string](row, "finalization_status") == deadLetter &&
		field[string](job, "status") == deadLetter &&
		field[string](job, "terminal_outcome") == "failure" &&
		field[string](job, "last_failure_code") == string(finalization.CauseUnreadable) {
		return field[string](job, "job_id")
	}
	return ""
}
