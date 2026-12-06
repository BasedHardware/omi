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

// AdmitFoldedSync keeps the live deletion markers and the source in the same
// transaction as the bind. The SQL reservation remains initializing until commit.
func (s Store) AdmitFoldedSync(ctx context.Context, a queue.Admitting, req finalization.AdmissionRequest, reserve func(finalization.Intent, bool) error) (finalization.Intent, error) {
	ref := req.Ref
	var reserved finalization.Intent
	var writeWithSnapshot bool
	admit := func(tx *docstore.Tx, path docstore.Ref, row document, version time.Time) error {
		writeWithSnapshot = false
		intent := plannedSyncIntent(ref, row)
		// An aborted attempt may already have reserved SQL. Do not switch
		// to another input or bind after the original input becomes ineligible.
		if reserved != (finalization.Intent{}) && intent != reserved {
			return finalization.ErrStale
		}
		if intent == (finalization.Intent{}) {
			return nil
		}
		bound := row[foldedCustodyField] != nil
		var bind func() error
		if !bound {
			var err error
			bind, err = s.checkPendingBind(tx, req, intent, path, row, version)
			if err != nil {
				return err
			}
			if bind == nil {
				reserved = finalization.Intent{}
				return nil
			}
		}
		if err := reserve(intent, bound); err != nil {
			return err
		}
		reserved = intent
		if bind == nil {
			return nil
		}
		writeWithSnapshot = hasHeldWakeSnapshot(req)
		return bind()
	}
	err := s.foldedAdmissionTxn(ctx, a, ref, "admission", admit)
	if writeWithSnapshot && wakeVersionConflict(err) {
		// The commit was rejected atomically. Keep the SQL reservation tied
		// to the same intent and recheck the source, authority and live wake.
		req.OutboxSnapshot = finalization.OutboxSnapshot{}
		err = s.foldedAdmissionTxn(ctx, a, ref, "admission", admit)
	}
	if err != nil {
		return finalization.Intent{}, err
	}
	return reserved, nil
}

func hasHeldWakeSnapshot(req finalization.AdmissionRequest) bool {
	return req.OutboxWake != "" && !req.OutboxSnapshot.UpdateTime.IsZero() &&
		req.OutboxSnapshot.DueAt > 0 && !math.IsInf(req.OutboxSnapshot.DueAt, 0)
}

func wakeVersionConflict(err error) bool {
	var call *docstore.CallError
	return errors.Is(err, docstore.ErrMissing) || (errors.As(err, &call) && call.Code == "FailedPrecondition")
}

func (s Store) checkPendingBind(tx *docstore.Tx, req finalization.AdmissionRequest, intent finalization.Intent, path docstore.Ref, row document, version time.Time) (func() error, error) {
	if req.PendingOwnerEpoch > 0 && req.PendingOwnerEpoch != intent.OwnerEpoch-1 {
		return nil, finalization.ErrStale
	}
	if req.ExpectedSourceRevision > 0 && req.ExpectedSourceRevision != intent.SourceRevision {
		return nil, finalization.ErrSourceChanged
	}
	match, purge, err := syncPinAuthority(tx, intent.Ref.Owner, row)
	if err != nil {
		return nil, err
	}
	if !match {
		return nil, releaseSyncPin(tx, intent, path, req.OutboxWake, purge)
	}
	return s.prepareSyncBind(tx, intent, path, row, version, req)
}

func (s Store) prepareSyncBind(tx *docstore.Tx, intent finalization.Intent, path docstore.Ref, row document,
	version time.Time, req finalization.AdmissionRequest,
) (func() error, error) {
	if s.StageSyncBind == nil {
		return nil, finalization.ErrInvalid
	}
	patch := syncBinding(intent, s.Clock.Now().UTC(), row[pinAuthorityField])
	if err := checkFoldedSize(row, patch); err != nil {
		return nil, err
	}
	var wake heldWake
	var err error
	if hasHeldWakeSnapshot(req) {
		wake.ref, err = heldWakeRef(intent.Ref)
		wake.dueAt = req.OutboxSnapshot.DueAt + ownershipProbeSeconds
		wake.version = req.OutboxSnapshot.UpdateTime
	} else {
		wake, err = readHeldWake(tx, intent.Ref, req.OutboxWake)
	}
	if err != nil {
		return nil, err
	}
	return func() error {
		if err := s.StageSyncBind(tx, intent.Ref, path, patch, version); err != nil {
			return err
		}
		return wake.park(tx)
	}, nil
}

func plannedSyncIntent(ref finalization.Ref, row document) finalization.Intent {
	owner := field[string](row, "finalization_engine")
	revision := field[int64](row, "finalization_revision")
	epoch := field[int64](row, "finalization_owner_epoch")
	source := field[int64](row, "sync_content_revision")
	if epoch <= 0 || revision < 0 || source <= 0 {
		return finalization.Intent{}
	}
	job := field[map[string]any](row, foldedCustodyField)
	id := foldedJobID(row, job)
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
	if hasProcessingHold {
		state := field[map[string]any](row, "sync_processing_hold")
		held, known := state["held"].(bool)
		hasProcessingHold = !known || held || state["pending_since"] != nil
	}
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
	case rules.UseBound:
		return bound
	case rules.BindNext:
		if epoch < math.MaxInt64 && revision < math.MaxInt64 {
			return finalization.Intent{Ref: ref, JobID: finalization.JobID(ref, revision+1), Trigger: rules.SyncUpdate,
				OwnerEpoch: epoch + 1, Revision: revision + 1, SourceRevision: source}
		}
	case rules.Refuse:
		return finalization.Intent{}
	}
	return finalization.Intent{}
}

func syncBinding(intent finalization.Intent, now time.Time, authority any) document {
	return document{
		"status": string(rules.Processing), "finalization_engine": "go", "finalization_owner_epoch": intent.OwnerEpoch,
		"finalization_job_id": intent.JobID, "finalization_revision": intent.Revision,
		pinAuthorityField: docstore.DeleteField,
		foldedCustodyField: document{
			"generation": foldedGeneration, "job_id": intent.JobID, "uid": intent.Ref.Owner, "conversation_id": intent.Ref.ID,
			"source_revision": intent.SourceRevision, "processing_trigger": string(intent.Trigger), "status": queued,
			"finalization_engine": "go", "finalization_owner_epoch": intent.OwnerEpoch, "finalization_revision": intent.Revision,
			"schema_version": int64(1), "created_at": now, "updated_at": now, "dispatch_generation": int64(1),
			pinAuthorityField: authority,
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
	err := s.foldedAdmissionTxn(ctx, g, intent.Ref, "admission_expire", func(tx *docstore.Tx, ref docstore.Ref, row document, _ time.Time) error {
		expired = true
		if matchesFoldedJob(intent, row, field[map[string]any](row, foldedCustodyField)) {
			expired = false
			return nil
		}
		if field[string](row, "finalization_engine") != "pending" || field[int64](row, "finalization_owner_epoch") != intent.OwnerEpoch-1 {
			return nil
		}
		// Seal this epoch even if the source advanced while SQL was waiting.
		return tx.Update(ref, document{
			"finalization_engine": "python", "finalization_owner_epoch": intent.OwnerEpoch,
			pinAuthorityField: docstore.DeleteField,
		})
	})
	return expired, err
}

func (s Store) foldedAdmissionTxn(ctx context.Context, live docstore.Live, ref finalization.Ref, phase string,
	fn func(*docstore.Tx, docstore.Ref, document, time.Time) error,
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
		var version time.Time
		if !deleted {
			var readErr error
			if version, readErr = tx.GetVersion(path, &row); readErr != nil {
				return readErr
			}
		}
		return fn(tx, path, row, version)
	})
	if s.ObserveFoldedAttempts != nil {
		s.ObserveFoldedAttempts(phase, attempts)
	}
	return classify(err)
}
