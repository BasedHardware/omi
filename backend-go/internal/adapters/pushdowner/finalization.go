package pushdowner

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// FinalizationStatus reads the durable decision for a delayed legacy 104. Only
// Python can claim or advance the generation, including after a lease expires.
func (s Store) FinalizationStatus(ctx context.Context, uid string, p pushd.Process) (string, error) {
	ref, err := docstore.Doc("conversation_finalization_jobs", p.FinalizationJobID)
	if err != nil {
		return "", err
	}
	var status string
	err = s.Docs.FencedRead(ctx, socket(uid), uid, func(tx *docstore.Tx) error {
		var job map[string]any
		exists, getErr := tx.Get(ref, &job)
		if getErr != nil {
			return getErr
		}
		status = "missing"
		if exists && job["uid"] == uid {
			status = jobStatus(job, p, s.Clock.Now())
		}
		return nil
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return "account_pending_deletion", nil
	}
	return status, err
}

func jobStatus(job map[string]any, p pushd.Process, now time.Time) string {
	engine, explicit := job["finalization_engine"]
	epoch, hasEpoch := job["finalization_owner_epoch"]
	n, validEpoch := epoch.(int64)
	status, hasStatus := job["status"].(string)
	generation, hasGeneration := job["dispatch_generation"].(int64)
	if !hasGeneration || generation == 0 {
		generation = 1
	}
	until, leased := job["lease_expires_at"].(time.Time)
	resume, scheduled := job["sync_revision_not_before"].(time.Time)
	needsKeys := pyvalue.Truthy(job["requires_byok"])
	switch {
	case explicit && (engine != "python" || !validEpoch || n <= 0) || !explicit && hasEpoch:
		return "finalization_owned_elsewhere"
	case job["conversation_id"] != p.ConversationID:
		return "identity_mismatch"
	case status == "completed" && job["finalization_outcome"] == "fenced":
		return "fenced"
	case hasStatus && (status == "completed" || status == "dead_letter"):
		return status
	case status == "blocked_byok" || needsKeys && !p.HasBYOK:
		return "blocked_byok"
	case p.DispatchGeneration != nil && generation != *p.DispatchGeneration:
		return "stale_generation"
	case pyvalue.Truthy(job["finalization_waiting_on_owner"]) || pyvalue.Truthy(job["sync_revision_waiting"]) && (!p.HasBYOK || !needsKeys || !scheduled || now.Before(resume)):
		return "not_actionable"
	case status == "leased" && leased && until.After(now):
		return "leased"
	case status == "queued" || status == "leased":
		return "queued"
	default:
		return "not_actionable"
	}
}
