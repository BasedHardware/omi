package syncintake

import (
	"bytes"
	"context"
	"crypto/sha256"
	"errors"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// maxRetryReuseAge leaves a reused copy at least 6 days and 23 hours of the staging
// bucket's 7 days, about what a new one has.
const maxRetryReuseAge = time.Hour

type retryStore interface {
	RetryMissing(context.Context, queue.Admitting, string, string, string, int64, int64, []session.IdempotencyKey, func(queue.Admitting, session.Session) error, func(queue.Admitting, session.IdempotencyKey) (session.ObjectRef, error)) error
}

func (s *Store) retryMissing(ctx context.Context, a queue.Admitting, b api.Batch, raw [][]byte, auth authority, status api.Status) (api.Status, error) {
	if s.AllowRetry == nil || !b.OrdinaryWAL() || (status.State != "failed" && status.State != "partial_failure") || status.Failed <= 0 || !s.retrySelected(ctx, a, status.Failed) {
		return status, a.Err()
	}
	store, ok := s.Receipts.(retryStore)
	if !ok || s.DiscardRetry == nil {
		return api.Status{}, api.ErrUnavailable
	}
	input, err := s.decode(ctx, b.Files, raw)
	if err != nil {
		return api.Status{}, err
	}
	data := make(map[session.IdempotencyKey][]byte)
	var keys []session.IdempotencyKey
	for _, part := range input {
		key := session.Key(a.Tenant(), part.CaptureStart, sha256.Sum256(part.Bytes))
		keys = append(keys, key)
		if !part.Silent {
			data[key] = part.Bytes
		}
	}
	check := func(a queue.Admitting, binding session.Session) error {
		next, e := s.admit(ctx, a, b)
		if e != nil {
			return e
		}
		if !s.retrySelected(ctx, a, 0) || !next.same(auth) || !next.planOK || !auth.planOK || next.plan.Plan != auth.plan.Plan || next.plan.PaidUntil != auth.plan.PaidUntil || next.plan.NewFree != auth.plan.NewFree {
			return api.ErrUnavailable
		}
		return s.checkRetryTarget(ctx, a, binding)
	}
	stage := func(a queue.Admitting, key session.IdempotencyKey) (session.ObjectRef, error) {
		return s.stageRetry(ctx, a, key, data[key])
	}
	if err = store.RetryMissing(ctx, a, b.ContentID, status.JobID, auth.target, auth.epoch, auth.generation, keys, check, stage); err != nil {
		if errors.Is(err, session.ErrAbsent) {
			return status, a.Err()
		}
		return api.Status{}, err
	}
	// Only the normal status endpoint can acknowledge processing and publication.
	return api.Status{JobID: status.JobID, State: "queued", Poll: new(3000), Segments: len(input), Files: len(raw), Lane: b.Lane}, nil
}

func (s *Store) checkRetryTarget(ctx context.Context, a queue.Admitting, r session.Session) error {
	if r.ConversationID != "" && r.ConversationID != r.ID || r.ConversationID == "" && r.Flushed != 0 {
		return api.ErrUnavailable
	}
	uid := a.Tenant()
	return s.Docs.FencedRead(ctx, a, uid, func(tx *docstore.Tx) error { return checkRetryCard(tx, uid, r.ID, r) })
}

func (s *Store) stageRetry(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, audio []byte) (session.ObjectRef, error) {
	if len(audio) == 0 {
		return session.ObjectRef{}, api.ErrUnavailable
	}
	writes, ok := s.Intake.Objects.(*staging)
	if !ok {
		return session.ObjectRef{}, api.ErrUnavailable
	}
	writes.retry = true
	ref, e := writes.Stage(ctx, a, key, audio)
	if e != nil {
		return session.ObjectRef{}, e
	}
	saved, e := s.Intake.Objects.Open(ctx, a, key, ref)
	if e != nil || !bytes.Equal(saved, audio) {
		return session.ObjectRef{}, api.ErrUnavailable
	}
	// An interrupted retry can leave its copy behind. Reuse it only while it has
	// nearly all of its time left. Stage does not list it for DiscardRetry.
	if _, fresh := writes.created[key]; !fresh {
		if reusable, e := writes.RetryReusable(ctx, a, key, ref, s.Clock.Now(), maxRetryReuseAge); e != nil || !reusable {
			return session.ObjectRef{}, api.ErrUnavailable
		}
	}
	return ref, nil
}

func retryCardMatches(r session.Session, card row) bool {
	if r.ConversationID == "" {
		return card == nil
	}
	if v := card["visibility"]; v != nil && v != "" && v != "private" {
		return false
	}
	if r.Flushed > 0 && (card["user_title"] != nil && card["user_title"] != "" || denied(card, "starred", "folder_user_set", "has_transcript_corrections")) {
		return false
	}
	return card["sync_batch_session_id"] == r.ID && card["sync_batch_session_revision"] == r.Flushed &&
		card["home_hidden_reason"] != "pre_account_untrusted_capture" &&
		!denied(card, "pre_pairing_quarantined", "deleted", "discarded", "is_deleted", "v3_audio_purge_pending", "record_audio_removal_pending", "uses_custom_stt") &&
		card["deleted_at"] == nil && card["deleted_spans"] == nil && card["sync_merged_into"] == nil && card["private_cloud_sync_enabled"] != false
}

func checkRetryCard(tx *docstore.Tx, uid, id string, r session.Session) error {
	tomb, e := read(tx, "users", uid, "deleted_conversations", id)
	if e != nil {
		return e
	}
	if tomb != nil {
		return api.ErrPrivacyBlocked
	}
	card, e := read(tx, "users", uid, "conversations", id)
	if e != nil {
		return e
	}
	if !retryCardMatches(r, card) {
		return api.ErrUnavailable
	}
	return nil
}

// The operator can stop retries independently of normal uploads. Without
// an affirmative decision the original receipt remains the only response.
// Do not open rollout_cohorts/phone-upload-retry before apid's database login
// has the UPDATE columns that README.md lists: it refuses every repair until then.
func (s *Store) retrySelected(ctx context.Context, a queue.Admitting, charge int) bool {
	var control row
	err := s.Docs.FencedRead(ctx, a, a.Tenant(), func(tx *docstore.Tx) error {
		var err error
		control, err = read(tx, "rollout_cohorts", "phone-upload-retry")
		return err
	})
	return err == nil && s.AllowRetry(control, a.Tenant(), charge)
}
