package pipelinehttpstore

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Finish settles only the current generation and lease.
func (s Store) Finish(ctx context.Context, c apix.Call, w work, r pipelinehttp.Result) (string, error) {
	if w.ID == "" {
		return "", s.finishBuilder(ctx, c, w, r)
	}
	if action(w) == "shadow-project" {
		return "", c.Err()
	}
	ref, err := target(w)
	if err != nil {
		return "", err
	}
	var stop string
	err = s.fenced(ctx, c, w.Owner, ref, func(tx *docstore.Tx, m row) error {
		now := seconds(s.Clock.Now())
		var patch row
		switch {
		case w.Generation > 0:
			patch, stop = finalFinish(m, w, r, now)
		case w.Kind != "":
			patch, stop = outboxFinish(m, w, r, now)
		default:
			patch, stop = recoveryFinish(m, w, r, now)
		}
		if patch == nil {
			return nil
		}
		return tx.Update(ref, patch)
	})
	if w.Kind == "finalize" && ctx.Err() == nil {
		err = errors.Join(err, s.release(ctx, w))
	}
	return stop, err
}

func finalFinish(m row, w work, r pipelinehttp.Result, now float64) (row, string) {
	if !python(m) || generation(m) != w.Generation || int64(number(m["finalization_owner_epoch"])) != w.OwnerEpoch || m["status"] != "leased" || int64(number(m["lease_epoch"])) != w.Epoch || number(m["lease_expires_at"]) <= now {
		return nil, "completion_conflict"
	}
	patch := row{"lease_expires_at": nil, "status": "completed"}
	switch r.Outcome {
	case "retry", "":
		patch["attempt_count"] = w.RetryCount + 1
		if w.FinalAttempt {
			patch["status"] = "dead_letter"
			return patch, "dead_letter"
		}
		patch["status"] = "queued"
		return patch, "retry"
	case "deferred", "account_pending_deletion":
		patch["status"] = "queued"
	case "fenced":
		patch["finalization_outcome"] = "fenced"
	}
	return patch, ""
}

func outboxFinish(m row, w work, r pipelinehttp.Result, now float64) (row, string) {
	key, lease := keys(w)
	if m[lease] != w.Lock || number(m["lease_until"]) <= now || m["dormant"] == true {
		return nil, "stale"
	}
	patch := row{lease: nil, "lease_until": 0}
	if m[key] != w.Token {
		if lease == "owner" {
			return patch, "stale"
		}
		return nil, "stale"
	}
	if r.Outcome == "retry" || r.Outcome == "busy" || r.Outcome == "deferred" {
		return patch, ""
	}
	switch w.Kind {
	case "provider_stt":
		patch["state"] = "closed"
		patch["closed_reason"] = r.Reason
	case "batch_final_pass":
		patch["outcome"] = r.Outcome
	default:
		patch["dormant"] = true
	}
	return patch, ""
}

func recoveryFinish(m row, w work, r pipelinehttp.Result, now float64) (row, string) {
	if m["recovery_lock"] != w.Lock || number(m["recovery_until"]) <= now {
		return nil, "held"
	}
	patch := row{"recovery_until": 0, "recovery_lock": nil}
	if action(w) == "shadow-recover" {
		patch["state"] = "settled"
		patch["outcome"] = r.Outcome
	}
	if r.Outcome == "recovered" || r.Outcome == "reconciled" || r.Outcome == "projected" {
		patch["recovery_receipt"] = w.Operation
	}
	return patch, ""
}
