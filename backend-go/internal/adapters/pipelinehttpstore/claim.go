package pipelinehttpstore

import (
	"context"
	"errors"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type work = pipelinehttp.Work
type claim = pipelinehttp.Claim

func collectionFor(w work) string {
	collection := jobs(w.Stage)
	if action(w) == "shadow-recover" || action(w) == "shadow-project" {
		collection = "batch_pipeline_" + w.Stage + "_shadow_jobs"
	}
	switch w.Kind {
	case "provider_stt":
		collection = "batch_pipeline_" + w.Stage + "_provider_stt_outbox"
	case "batch_final_pass":
		collection = "batch_pipeline_" + w.Stage + "_speaker_final_pass_outbox"
	case "enrichment", "sync_reprocess":
		collection = "sync_reprocess_outbox"
	case "finalize", "merge", "quiet":
		collection = "conversation_finalization_jobs"
	}
	return collection
}

func target(w work) (docstore.Ref, error) {
	return docstore.Doc(collectionFor(w), w.ID)
}

func missing(w work) claim {
	switch w.Kind {
	case "finalize":
		return claim{Stop: "dropped", Reason: "missing"}
	case "quiet", "merge":
		return claim{Stop: "stale"}
	case "":
		if action(w) == "shadow-project" {
			return claim{Stop: "not_eligible"}
		}
		return claim{Stop: "held"}
	default:
		return claim{Stop: "stale", Reason: "stale_token"}
	}
}

// Claim resolves ownership and acquires a durable delivery lease.
func (s Store) Claim(ctx context.Context, c apix.Call, w work) (pipelinehttp.Claim, error) {
	if err := c.Err(); err != nil {
		return claim{}, err
	}
	if w.ID == "" {
		return s.builder(ctx, c, w)
	}
	ref, err := target(w)
	if err != nil {
		return claim{}, err
	}
	m, err := s.lookup(ctx, collectionFor(w), w.ID)
	if err != nil {
		return claim{}, err
	}
	if len(m) == 0 {
		return missing(w), nil
	}
	w.Owner = ownerOf(m)
	identity := w.Action
	if w.Kind == "sync_reprocess" || w.Kind == "enrichment" {
		identity = "sync_reprocess_outbox"
	}
	w.Operation = digest(w.Stage + "\x00" + identity + "\x00" + w.Owner + "\x00" + w.ID + "\x00" + w.Token + "\x00" + strconv.FormatInt(w.Generation, 10))
	w.Lock = token()
	if w.Kind == "finalize" {
		if !python(m) {
			return claim{Stop: "dropped", Reason: "finalization_owned_elsewhere"}, nil
		}
		ok, e := s.Redis.Claim(ctx, lockKey(w), w.Lock, 30*time.Minute)
		if e != nil {
			return claim{}, e
		}
		if !ok {
			return claim{Stop: "locked"}, nil
		}
	}
	cl, err := s.acquire(ctx, c, w, ref)
	if w.Kind == "finalize" && (err != nil || cl.Stop != "") {
		err = errors.Join(err, s.release(ctx, w))
	}
	if blocked(err) {
		return claim{Stop: "persistence_fenced"}, nil
	}
	return cl, err
}

func lockKey(w work) string {
	prefix := ""
	if w.Stage != "prod" {
		prefix = w.Stage + ":"
	}
	return prefix + "sync_job_lock:listen-finalization:" + w.ID
}

func (s Store) release(ctx context.Context, w work) error {
	_, err := s.Redis.Do(ctx, "EVAL", "if redis.call('get',KEYS[1]) == ARGV[1] then return redis.call('del',KEYS[1]) end return 0", "1", lockKey(w), w.Lock)
	return err
}

func (s Store) acquire(ctx context.Context, c apix.Call, w work, ref docstore.Ref) (claim, error) {
	var cl claim
	err := s.fenced(ctx, c, w.Owner, ref, func(tx *docstore.Tx, m row) error {
		cl = claim{Work: w}
		cl.Work.Conversation = text(m["conversation_id"])
		cl.Work.BlobURI = text(m["audio_uri"])
		now := s.Clock.Now()
		var patch row
		switch {
		case w.Generation > 0:
			patch = s.finalClaim(&cl, m, now)
		case w.Kind != "":
			patch = s.outboxClaim(&cl, m, seconds(now))
		default:
			patch = recoveryClaim(&cl, m, seconds(now))
		}
		if patch == nil {
			return nil
		}
		return tx.Update(ref, patch)
	})
	return cl, err
}

func recoveryClaim(cl *claim, m row, now float64) row {
	w := cl.Work
	patch := row{"recovery_lock": w.Lock, "recovery_until": now + 900}
	ours := m["recovery_lock"] == w.Lock // The claim's commit landed and its reply was lost.
	switch action(w) {
	case "shadow-project":
		cl.Work.BlobURI = ""
		if m["shadow"] != true || m["state"] != "running" && m["state"] != "recovering" || m["projection_attempted_at"] != nil || m["projection_reserved_at"] == nil {
			cl.Stop = "not_eligible"
			return nil
		}
		return row{"projection_attempted_at": now}
	case "shadow-recover":
		if m["shadow"] != true || m["state"] != "recovery_ready" && !ours {
			cl.Stop = "held"
			return nil
		}
		cl.Work.BlobURI = text(as[row](m["item"])["audio_uri"])
		patch["state"] = "recovering"
		patch["recovery_started_at"] = now
	default:
		if m["state"] != "quarantined" || number(m["recovery_until"]) > now && !ours || m["recovery_receipt"] == w.Operation {
			cl.Stop = "held"
			return nil
		}
	}
	return patch
}

func python(m row) bool {
	engine, has := m["finalization_engine"]
	epoch, exists := m["finalization_owner_epoch"]
	value, valid := epoch.(int64)
	return !has && !exists || engine == "python" && valid && value > 0
}

func generation(m row) int64 {
	if m["dispatch_generation"] == nil {
		return 1
	}
	return int64(number(m["dispatch_generation"]))
}

func refusal(m row, w work) string {
	switch {
	case w.Kind == "merge" && m["kind"] != "conversation_merge" || w.Kind == "quiet" && m["kind"] != "listen_quiet_check":
		return "not_actionable"
	case !python(m):
		return "finalization_owned_elsewhere"
	case m["status"] == "completed" && m["finalization_outcome"] == "fenced":
		return "fenced"
	case m["status"] == "dead_letter":
		return "dead_letter"
	case m["status"] == "blocked_byok" || m["requires_byok"] == true:
		return "blocked_byok"
	case generation(m) != w.Generation:
		return "stale_generation"
	case m["finalization_waiting_on_owner"] == true || m["sync_revision_waiting"] == true || m["status"] != "queued" && m["status"] != "leased" && (w.Kind != "quiet" || m["status"] != "waiting_quiet"):
		return "not_actionable"
	}
	return ""
}

func (s Store) limit() int64 {
	if s.MaxAttempts > 0 {
		return s.MaxAttempts
	}
	return 5
}

func (s Store) finalClaim(cl *claim, m row, now time.Time) row {
	w := &cl.Work
	if m["status"] == "completed" && m["finalization_outcome"] != "fenced" && python(m) {
		cl.Stop = "completed"
		return nil
	}
	if why := refusal(m, *w); why != "" {
		cl.Stop, cl.Reason = "dropped", why
		if w.Kind != "finalize" {
			cl.Stop, cl.Reason = "stale", ""
		}
		return nil
	}
	// A commit whose reply was lost runs this again: the lease it finds is its own.
	ours := m["status"] == "leased" && m["lease_claim_id"] == w.Lock
	if m["status"] == "leased" && !ours && number(m["lease_expires_at"]) > seconds(now) {
		cl.Stop = "leased"
		return nil
	}
	claims := int64(number(m["worker_claim_count"]))
	failures := max(claims, int64(number(m["attempt_count"])))
	if ours {
		claims--
		failures = int64(number(m["attempt_count"]))
	}
	if failures >= s.limit() {
		if m["fanout_status"] == "completed" {
			cl.Stop = "done"
			return row{"status": "completed"}
		}
		cl.Stop = "dead_letter"
		return row{"status": "dead_letter"}
	}
	w.Epoch = int64(number(m["lease_epoch"]))
	if !ours {
		w.Epoch++
	}
	w.OwnerEpoch = int64(number(m["finalization_owner_epoch"]))
	w.RetryCount = max(w.RetryCount, failures)
	w.FinalAttempt = w.RetryCount >= s.limit()-1
	return row{"status": "leased", "leased_at": now, "lease_expires_at": now.Add(25 * time.Minute), "lease_epoch": w.Epoch, "lease_claim_id": w.Lock, "worker_claim_count": claims + 1, "attempt_count": failures}
}
