package main

import (
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"fmt"
	"log/slog"
	"math"
	"os"
	"slices"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (b *batch) heldCommit() (apix.Unit, error) {
	if b.docs != nil {
		if err := crypt.Check(os.Getenv("ENCRYPTION_SECRET")); err != nil {
			return apix.Unit{}, err
		}
	}
	return b.commitUnit(clock.System{}), nil
}

func (b *batch) commitUnit(now clock.Clock) apix.Unit {
	if b.docs == nil {
		return synchttp.HeldCommit("", nil)
	}
	stage := strings.ToLower(strings.TrimSpace(os.Getenv("OMI_ENV_STAGE")))
	codec := crypt.New(os.Getenv("ENCRYPTION_SECRET"))
	return synchttp.HeldCommit(stage, func(ctx context.Context, c apix.Call, q synchttp.LocalTranscript) (synchttp.ReplayReceipt, error) {
		plan := heldWrite{uid: c.Tenant(), ns: "batch_pipeline_" + stage, now: now.Now().UTC(), codec: codec, input: q}
		err := b.docs.Fenced(ctx, c, plan.uid, plan.prepare)
		if err != nil || plan.receipt.Retry {
			return plan.receipt, err
		}
		if plan.created != "" {
			if id, e := uuid.NewRandom(); e == nil && c.Err() == nil {
				bounded, cancel := context.WithTimeout(ctx, 250*time.Millisecond)
				if e = b.redis.SetEX(bounded, "people_stats:v1:"+plan.uid+":generation", hex.EncodeToString(id[:]), 24*time.Hour); e != nil {
					slog.WarnContext(ctx, "held people stats invalidation failed")
				}
				cancel()
			}
			if _, cacheErr := b.redis.Do(ctx, "SET", "user:"+plan.uid+":data_protection_level", plan.created, "NX"); cacheErr != nil {
				slog.WarnContext(ctx, "held creation cache fill failed")
			}
		}
		// An independent creation survives a failed settlement. Its deterministic
		// ID turns the next attempt into a rejoin without releasing the hold early.
		if err = b.docs.Fenced(ctx, c, plan.uid, plan.settle); err != nil {
			return plan.receipt, err
		}
		if _, cacheErr := b.redis.Del(ctx, "cache:"+base64.StdEncoding.EncodeToString([]byte("batch_held_audio_summary:"+plan.uid))); cacheErr != nil {
			slog.WarnContext(ctx, "held summary invalidation failed")
		}
		if plan.retire {
			return plan.receipt, replayProblem("target_conversation_not_found")
		}
		return plan.receipt, nil
	})
}

type heldWrite struct {
	uid, ns, created string
	now              time.Time
	codec            crypt.Codec
	input            synchttp.LocalTranscript
	receipt          synchttp.ReplayReceipt
	jobs             []map[string]any
	version          time.Time
	retire           bool
}

func replayProblem(code string) error { return synchttp.ReplayError{Code: code} }
func liveHeld(job map[string]any) bool {
	return pollTruthy(pollValue[map[string]any](job["projection_binding"])["record_origin"])
}

func (h *heldWrite) load(tx *docstore.Tx) ([]map[string]any, error) {
	jobs := make([]map[string]any, 0, len(h.input.IDs))
	for _, id := range h.input.IDs {
		job, err := pollDoc(tx, h.ns+"_jobs", id)
		if err != nil {
			return nil, err
		}
		if job["owner_id"] != h.uid {
			return nil, replayProblem("held_unit_not_found")
		}
		jobs = append(jobs, job)
	}
	return jobs, nil
}

func (h *heldWrite) resolve() error {
	target := h.input.Target
	receipt := pollValue[string](h.jobs[0]["local_replay_conversation_id"])
	for _, job := range h.jobs {
		if job["local_replay_conversation_id"] != receipt {
			receipt = ""
		}
	}
	if receipt == "" {
		if err := h.validatePending(); err != nil {
			return err
		}
	}
	inferred, err := h.infer(receipt)
	if err != nil {
		return err
	}
	if target == "" {
		target = inferred
	}
	if inferred != "" && inferred != target || receipt != "" && target != "" && target != receipt {
		return replayProblem("target_conversation_mismatch")
	}
	h.receipt = synchttp.ReplayReceipt{ID: target, Existing: target != "", Retry: receipt != ""}
	if receipt != "" {
		if !synchttp.ReplayTarget(receipt) {
			return replayProblem("invalid_target_conversation_id")
		}
		h.receipt.ID = receipt
	} else if target == "" {
		h.receipt.ID = uuid.NewSHA1(uuid.NameSpaceURL, []byte("omi:held-local-replay:"+h.uid+":"+h.input.Session)).String()
	}
	return nil
}

func (h *heldWrite) target(tx *docstore.Tx) (map[string]any, time.Time, error) {
	cid := h.receipt.ID
	tomb, err := pollDoc(tx, "users", h.uid, "deleted_conversations", cid)
	if err != nil {
		return nil, time.Time{}, err
	}
	if tomb != nil {
		return nil, time.Time{}, replayProblem("target_conversation_not_found")
	}
	ref, err := docstore.Doc("users", h.uid, "conversations", cid)
	if err != nil {
		return nil, time.Time{}, err
	}
	var row map[string]any
	version, err := tx.GetVersion(ref, &row)
	if err != nil || len(row) == 0 || pollTruthy(row["deleted"]) {
		return nil, version, err
	}
	for key, want := range map[string]string{"id": cid, "owner_uid": h.uid, "owner_id": h.uid, "uid": h.uid} {
		if v, set := row[key]; set && v != want {
			return nil, version, replayProblem("held_unit_not_found")
		}
	}
	if _, retained := row["retained_without_transcription_at"]; retained || row["status"] != "completed" || pollTruthy(row["sync_merged_into"]) {
		return nil, version, replayProblem("replay_not_persisted")
	}
	return row, version, nil
}

func (h *heldWrite) prepare(tx *docstore.Tx) error {
	h.created = ""
	h.retire = false
	jobs, err := h.load(tx)
	if err != nil {
		return err
	}
	h.jobs = jobs
	if err = h.resolve(); err != nil {
		return err
	}
	row, version, err := h.target(tx)
	if err != nil {
		return err
	}
	h.version = version
	if h.receipt.Retry {
		return h.validateReceipt(row)
	}
	if row == nil {
		if h.receipt.Existing && slices.ContainsFunc(jobs, liveHeld) {
			h.retire = true
			return nil
		}
		if h.receipt.Existing || !version.IsZero() {
			return replayProblem("target_conversation_not_found")
		}
	}
	if pollTruthy(row["has_transcript_corrections"]) {
		return replayProblem("replay_not_persisted")
	}
	if row != nil {
		return nil
	}
	user, err := pollDoc(tx, "users", h.uid)
	if err != nil {
		return err
	}
	if user == nil || user["migration_status"] != nil {
		return synchttp.ErrPrivacyBlocked
	}
	patch, err := h.conversation(row, user)
	if err != nil {
		return err
	}
	h.created = pollValue[string](patch["data_protection_level"])
	return h.create(tx, patch)
}

type heldSettlement struct {
	id    string
	stamp bool
}

func (h *heldWrite) pending(tx *docstore.Tx, user map[string]any, generation int64) ([]heldSettlement, error) {
	current, err := h.load(tx)
	if err != nil {
		return nil, err
	}
	var ids []heldSettlement
	guarded := map[[2]string]bool{}
	for i, job := range current {
		if h.retire && (!liveHeld(job) || job["conversation_id"] != h.receipt.ID || job["state"] != "allowance_held" || pollTruthy(job["local_replay_conversation_id"])) {
			continue
		}
		if liveHeld(job) != liveHeld(h.jobs[i]) || liveHeld(job) && job["conversation_id"] != h.receipt.ID {
			return nil, replayProblem("replay_not_persisted")
		}
		if job["local_replay_conversation_id"] == h.receipt.ID {
			continue
		}
		if pollTruthy(job["local_replay_conversation_id"]) || job["state"] != "allowance_held" {
			return nil, synchttp.ReplayError{Code: "unit_not_held", Conversation: pollValue[string](job["conversation_id"])}
		}
		if err = h.authorize(tx, job, user, generation); err != nil {
			return nil, err
		}
		key := [2]string{pollValue[string](job["conversation_id"]), pollValue[string](job["capture_source_conversation_id"])}
		stamp := job["privacy_generation"] == nil && !guarded[key]
		if stamp {
			guarded[key] = true
		}
		ids = append(ids, heldSettlement{id: h.input.IDs[i], stamp: stamp})
	}
	return ids, nil
}

func (h *heldWrite) settle(tx *docstore.Tx) error {
	user, generation, err := pollAccount(tx, h.uid)
	if err != nil {
		return err
	}
	ids, err := h.pending(tx, user, generation)
	if err != nil {
		return err
	}
	hold, err := docstore.Doc(h.ns+"_allowance_holds", fmt.Sprintf("%x", sha256.Sum256([]byte(h.uid))))
	if err != nil {
		return err
	}
	var count map[string]any
	if len(ids) > 0 {
		if _, err = tx.Get(hold, &count); err != nil {
			return err
		}
	}
	if !h.retire && h.created == "" {
		if err = h.rejoin(tx, user); err != nil {
			return err
		}
	}
	now := float64(h.now.UnixMicro()) / 1e6
	patch := map[string]any{"state": "privacy_blocked", "token": "", "lease_until": 0.0, "merge_pending": false, "next": "", "privacy_blocked_at": now, "privacy_blocked_reason": "conversation_deleted"}
	if !h.retire {
		patch["privacy_blocked_reason"] = "owner_cancelled"
		patch["owner_cancelled_at"] = now
		patch["owner_cancelled_from"] = "allowance_held"
		patch["local_replayed_at"] = now
		patch["local_replay_conversation_id"] = h.receipt.ID
		patch["local_replay_session_id"] = h.input.Session
	}
	for _, job := range ids {
		if job.stamp {
			patch["privacy_generation"] = generation
		} else {
			delete(patch, "privacy_generation")
		}
		ref, err := docstore.Doc(h.ns+"_jobs", job.id)
		if err != nil {
			return err
		}
		if err = tx.Update(ref, patch); err != nil {
			return err
		}
	}
	if len(count) > 0 {
		n := max(0, int64(heldFloat(count["held_count"]))-int64(len(ids)))
		return tx.Update(hold, map[string]any{"held_count": n, "active": n > 0})
	}
	return nil
}

func heldFloat(x any) float64 {
	if v, ok := x.(apix.Float); ok {
		return float64(v)
	}
	if v, ok := x.(int64); ok {
		return float64(v)
	}
	return pollValue[float64](x)
}

func (h *heldWrite) bounds() (time.Time, time.Time) {
	var lo, hi time.Time
	for _, job := range h.jobs {
		if v := heldFloat(job["capture_at"]); v != 0 {
			start := time.UnixMicro(int64(math.Round(v * 1e6))).UTC()
			end := time.UnixMicro(int64(math.Round((v + heldFloat(job["duration_seconds"])) * 1e6))).UTC()
			if lo.IsZero() || start.Before(lo) {
				lo = start
			}
			if hi.IsZero() || end.After(hi) {
				hi = end
			}
		}
	}
	if !h.input.Start.IsZero() {
		lo = h.input.Start
	}
	if !h.input.Finish.IsZero() {
		hi = h.input.Finish
	}
	return lo, hi
}

func (h *heldWrite) infer(receipt string) (string, error) {
	var inferred string
	for _, job := range h.jobs {
		if liveHeld(job) {
			cid := pollValue[string](job["conversation_id"])
			if receipt != "" && cid != receipt {
				return "", replayProblem("target_conversation_mismatch")
			}
			if !synchttp.ReplayTarget(cid) {
				return "", replayProblem("invalid_target_conversation_id")
			}
			if inferred != "" && inferred != cid {
				return "", replayProblem("mixed_target_conversations")
			}
			inferred = cid
		}
	}
	return inferred, nil
}

func (h *heldWrite) validateReceipt(row map[string]any) error {

	if row == nil {
		return replayProblem("target_conversation_not_found")
	}
	ids := pollValue[[]any](row["local_replay_unit_ids"])
	for _, id := range h.input.IDs {
		if !slices.Contains(ids, any(id)) {
			return replayProblem("replay_not_persisted")
		}
	}
	return nil
}
func (h *heldWrite) authorize(tx *docstore.Tx, job, user map[string]any, generation int64) error {
	if job["journal_generation"] != nil {
		return synchttp.ErrUnavailable
	}
	if g := job["privacy_generation"]; g != nil && g != generation {
		return synchttp.ErrPrivacyBlocked
	}
	allowed, err := heldSources(tx, h.uid, job, user)
	if err != nil {
		return err
	}
	if !allowed {
		return synchttp.ErrPrivacyBlocked
	}
	return nil
}

func (h *heldWrite) rejoin(tx *docstore.Tx, user map[string]any) error {
	row, version, err := h.target(tx)
	if err != nil {
		return err
	}
	if row == nil {
		return replayProblem("target_conversation_not_found")
	}
	if !version.Equal(h.version) || pollTruthy(row["has_transcript_corrections"]) {
		return replayProblem("replay_not_persisted")
	}
	patch, err := h.conversation(row, user)
	if err != nil {
		return err
	}
	path, err := docstore.Doc("users", h.uid, "conversations", h.receipt.ID)
	if err != nil {
		return err
	}
	return conversations.StageSyncBind(tx, finalization.Ref{Owner: h.uid, ID: h.receipt.ID}, path, patch, h.version)
}

func (h *heldWrite) validatePending() error {

	for _, job := range h.jobs {
		if job["state"] == "committed" {
			return synchttp.ReplayError{Code: "already_processed_on_server", Conversation: pollValue[string](job["conversation_id"])}
		}
		if job["state"] != "allowance_held" || pollTruthy(job["local_replay_conversation_id"]) {
			return replayProblem("unit_not_held")
		}
	}
	return nil
}
