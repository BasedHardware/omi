package finalizationdocs

import (
	"context"
	"encoding/json"
	"errors"
	"maps"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Keep an explicit allowance for receipt growth and subsequent projections.
const (
	foldedAdmissionBytes = 768 << 10
	foldedReceiptReserve = 16 << 10
)

// ErrFoldedSize is a serving admission refusal before Go takes custody.
var ErrFoldedSize = errors.New("finalization documents: folded admission exceeds size budget")

// PlanFoldedSync reads the owner and source revision before queue admission.
func (s Store) PlanFoldedSync(ctx context.Context, a queue.Admitting, ref finalization.Ref) (finalization.Intent, bool, error) {
	var intent finalization.Intent
	var bound bool
	err := s.foldedAdmissionTxn(ctx, a, ref, "admission_plan", func(_ *docstore.Tx, _ docstore.Ref, row document) error {
		intent = plannedSyncIntent(ref, row)
		bound = intent.FoldedSync() && row[foldedCustodyField] != nil
		if intent.FoldedSync() && !bound {
			return checkFoldedSize(row, syncBinding(intent, s.Clock.Now().UTC()))
		}
		return nil
	})
	return intent, bound, err
}

func plannedSyncIntent(ref finalization.Ref, row document) finalization.Intent {
	owner := field[string](row, "finalization_engine")
	revision := field[int64](row, "finalization_revision")
	epoch := field[int64](row, "finalization_owner_epoch")
	source := field[int64](row, "sync_content_revision")
	if epoch <= 0 || revision < 0 || source <= 0 {
		return finalization.Intent{}
	}
	id := field[string](row, "finalization_job_id")
	job := field[map[string]any](row, foldedCustodyField)
	bound := finalization.Intent{Ref: ref, JobID: id, Trigger: rules.SyncUpdate, OwnerEpoch: epoch, Revision: revision, SourceRevision: field[int64](job, "source_revision")}
	existing := matchesFoldedJob(bound, row, job)
	lane := field[string](row, "record_lane_owner")
	protection := field[string](row, "data_protection_level")
	_, protectionSet := row["data_protection_level"]
	// Python data_protection_denies defaults a missing level to enhanced.
	// Refuse only an explicit level that is neither standard nor enhanced.
	explicitRestricted := protectionSet && protection != "standard" && protection != "enhanced"
	// Python owns the processing-hold lifecycle. Recheck at bind time because
	// a hold can arrive after the outbox callback reads the source.
	_, hasProcessingHold := row["sync_processing_hold"]
	pending := owner == "pending" && row[foldedCustodyField] == nil &&
		!hasProcessingHold &&
		!field[bool](row, "recording") && !field[bool](row, "v3_derived") &&
		!field[bool](row, "sync_bridge_pending") && field[string](row, "sync_merged_into") == "" &&
		field[string](row, "capture_group") == "" && lane != "batch_live_v1" && lane != "batch_sync_v1"
	facts := rules.AdmissionFacts{
		SyncCandidate: pending || existing, ExistingJob: existing, HasBinding: id != "",
		Status:    rules.Status(field[string](row, "status")),
		Deleted:   field[bool](row, "deleted") || field[bool](row, "is_deleted"),
		Discarded: field[bool](row, "discarded"), Deferred: field[bool](row, "deferred"),
		Protected: field[bool](row, "is_locked") || explicitRestricted,
	}
	switch rules.Admission(rules.SyncUpdate, time.Time{}, false, facts) {
	case rules.Refuse:
		return finalization.Intent{}
	case rules.UseBound:
		return bound
	case rules.BindNext:
		if epoch < math.MaxInt64 && revision < math.MaxInt64 {
			return finalization.Intent{Ref: ref, JobID: finalization.JobID(ref, revision+1), Trigger: rules.SyncUpdate,
				OwnerEpoch: epoch + 1, Revision: revision + 1, SourceRevision: source}
		}
	}
	return finalization.Intent{}
}

// BindFoldedSync commits the planned ownership epoch and folded metadata.
func (s Store) BindFoldedSync(ctx context.Context, a queue.Admitting, intent finalization.Intent) error {
	if s.StageSyncBind == nil || !intent.FoldedSync() {
		return finalization.ErrInvalid
	}
	now := s.Clock.Now().UTC()
	return s.foldedAdmissionTxn(ctx, a, intent.Ref, "admission_bind", func(tx *docstore.Tx, ref docstore.Ref, row document) error {
		if plannedSyncIntent(intent.Ref, row) != intent {
			return finalization.ErrStale
		}
		if row[foldedCustodyField] != nil {
			return nil
		}
		patch := syncBinding(intent, now)
		if err := checkFoldedSize(row, patch); err != nil {
			return err
		}
		return s.StageSyncBind(tx, intent.Ref, ref, patch)
	})
}

func syncBinding(intent finalization.Intent, now time.Time) document {
	return document{
		"status": string(rules.Processing), "finalization_engine": "go", "finalization_owner_epoch": intent.OwnerEpoch,
		"finalization_job_id": intent.JobID, "finalization_revision": intent.Revision,
		foldedCustodyField: document{
			"generation": foldedGeneration, "job_id": intent.JobID, "uid": intent.Ref.Owner, "conversation_id": intent.Ref.ID,
			"source_revision": intent.SourceRevision, "processing_trigger": string(intent.Trigger), "status": queued,
			"finalization_engine": "go", "finalization_owner_epoch": intent.OwnerEpoch, "finalization_revision": intent.Revision,
			"schema_version": int64(1), "created_at": now, "updated_at": now, "dispatch_generation": int64(1),
		},
	}
}

func checkFoldedSize(row, patch document) error {
	total := maps.Clone(row)
	maps.Copy(total, patch)
	encoded, err := json.Marshal(total)
	if err != nil || max(len(encoded), storedLowerBound(map[string]any(total)))+foldedReceiptReserve > foldedAdmissionBytes {
		return ErrFoldedSize
	}
	return nil
}

// ExpireFoldedSync arbitrates late binding using the same document and
// deletion guards as Bind. A winning bind preserves the SQL schedule. A
// winning expiry pins Python before the SQL job can become terminal.
func (s Store) ExpireFoldedSync(ctx context.Context, g queue.Guarded, intent finalization.Intent) (bool, error) {
	expired := false
	err := s.foldedAdmissionTxn(ctx, g, intent.Ref, "admission_expire", func(tx *docstore.Tx, ref docstore.Ref, row document) error {
		expired = true
		if matchesFoldedJob(intent, row, field[map[string]any](row, foldedCustodyField)) {
			expired = false
			return nil
		}
		if field[string](row, "finalization_engine") != "pending" || field[int64](row, "finalization_owner_epoch") != intent.OwnerEpoch-1 {
			return nil
		}
		// Seal this epoch even if the source advanced while SQL was waiting.
		return tx.Update(ref, document{"finalization_engine": "python", "finalization_owner_epoch": intent.OwnerEpoch})
	})
	return expired, err
}

func (s Store) foldedAdmissionTxn(ctx context.Context, live docstore.Live, ref finalization.Ref, phase string,
	fn func(*docstore.Tx, docstore.Ref, document) error,
) error {
	if !s.SyncOnly {
		return finalization.ErrInvalid
	}
	path, err := conversationRef(ref)
	if err != nil {
		return err
	}
	attempts, err := s.Docs.FencedLimited(ctx, live, ref.Owner, foldedTxnAttempts, func(tx *docstore.Tx) error {
		deleted, tombstoneErr := conversationTombstoned(tx, ref)
		if tombstoneErr != nil {
			return tombstoneErr
		}
		var row document
		if !deleted {
			if _, readErr := tx.Get(path, &row); readErr != nil {
				return readErr
			}
		}
		return fn(tx, path, row)
	})
	if s.ObserveFoldedAttempts != nil {
		s.ObserveFoldedAttempts(phase, attempts)
	}
	return classify(err)
}
