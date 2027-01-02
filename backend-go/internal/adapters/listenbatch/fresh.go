package listenbatch

import (
	"context"
	"errors"
	"log/slog"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
)

func (svc *Service) prepareFresh(ctx context.Context, tx *docstore.Tx, b *Binding, version string) error {
	if svc.Fresh == nil || svc.Redis == nil || svc.Clock == nil {
		return listen.ErrBatchFenced
	}
	b.Conversation, b.Recording, b.Generation = b.Origin, b.Origin, -1
	first := &initial{svc: svc, appVersion: version}
	var s snapshot
	// The origin session is already known absent in this read-only snapshot.
	recording, err := first.check(ctx, tx, &s, *b, svc.Clock.Now())
	if err != nil {
		return err
	}
	first.recording = recording
	b.Generation = s.generation
	b.proof = &proof{fresh: first, version: 1, encrypted: s.user["data_protection_level"] != "standard"}
	return nil
}

// check is repeated in the write transaction, including the absence proofs.
// Never repurpose a session whose conversation was deleted, a quiet receipt
// for an older incarnation, or an unbound pre-existing conversation.
func (i *initial) check(ctx context.Context, tx *docstore.Tx, s *snapshot, b Binding, now time.Time) (bool, error) {
	if err := s.privacy(tx, b, now); err != nil {
		return false, err
	}
	if !freshProfile(s.user, b.Policy.Platform, i.appVersion) {
		return false, listen.ErrBatchFenced
	}
	var err error
	s.conversation, _, err = load(tx, false, "users", b.Owner, "conversations", b.Origin)
	if err != nil {
		return false, err
	}
	id := finalization.QuietID(finalization.Ref{Owner: b.Owner, ID: b.Origin})
	s.job, _, err = load(tx, false, "conversation_finalization_jobs", id)
	if err != nil {
		return false, err
	}
	// Calendar evidence ingestion and meeting window selection belong to
	// Python. Defer even a possible overlap rather than dropping provenance.
	parent, err := docstore.Doc("users", b.Owner)
	if err != nil {
		return false, err
	}
	meeting, err := tx.HasChildMatching(parent, "meetings",
		docstore.Filter{Field: "start_time", Operator: "<", Value: now.Add(2 * time.Minute)},
		docstore.Filter{Field: "end_time", Operator: ">", Value: now.Add(-2 * time.Minute)})
	if err != nil {
		return false, err
	}
	if meeting {
		return false, listen.ErrBatchFenced
	}
	capable, err := i.svc.Fresh.capable(ctx, i.svc.Redis, b.Owner)
	if err != nil {
		return false, err
	}
	return i.svc.Fresh.resolve(tx, b.Owner, capable)
}

func (p *Producer) active(lease, boundary time.Time) row {
	b := p.binding
	return row{"version": int64(1), "token": p.token, "origin_id": b.Origin, "recording_session_id": b.Recording,
		"phase": "active", "lease_expires_at": lease, "boundary_at": boundary, "drained": false}
}

// A single epoch bracket covers Firestore retries. No opening event or
// first frame precedes the binding, producer, Home invalidation and wake.
func (p *Producer) create(ctx context.Context) error {
	b := p.binding
	first := p.fresh()
	err := bracket(ctx, p.redis, b.Owner+":"+b.Origin, p.missed, func() error {
		return p.docs.Fenced(ctx, owner(b.Owner), b.Owner, func(tx *docstore.Tx) error {
			var s snapshot
			var err error
			s.recording, _, err = load(tx, false, "users", b.Owner, "recording_sessions", b.Origin)
			if err != nil {
				return err
			}
			now := p.clock.Now().UTC().Truncate(time.Microsecond)
			recording, err := first.check(ctx, tx, &s, b, now)
			if err != nil {
				return err
			}
			if recording != first.recording || (s.user["data_protection_level"] != "standard") != b.proof.encrypted {
				return listen.ErrBatchFenced
			}
			return p.stageFresh(tx, &s, now)
		})
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return listen.ErrOwnerDeleting
	}
	if err != nil {
		return err
	}
	// This is the same expendable hint as set_in_progress_conversation_id.
	// Firestore remains authoritative if Redis is full or unavailable.
	hint, cancel := context.WithTimeout(ctx, 250*time.Millisecond)
	defer cancel()
	if _, err = p.redis.Do(hint, "SET", "users:"+b.Owner+":in_progress_memory_id", b.Origin, "EX", "300"); err != nil {
		slog.Debug("listend in-progress cache hint missed")
	}
	return nil
}

func (p *Producer) stageFresh(tx *docstore.Tx, s *snapshot, now time.Time) error {
	b := p.binding
	lease := now.Add(300 * time.Second)
	boundary := now.Add(4 * time.Hour)
	if midnight := s.midnight(now); midnight.Before(boundary) {
		boundary = midnight
	}
	if !boundary.After(now) {
		return listen.ErrBatchFenced
	}
	capture, err := p.emptyCapture(s.user, now)
	if err != nil {
		return err
	}
	capture[field] = p.active(lease, boundary)
	if err = p.chooseSealer(tx, capture); err != nil {
		return err
	}
	session := row{"schema_version": 1, "uid": b.Owner, "recording_session_id": b.Recording, "conversation_id": b.Conversation,
		"lifecycle_version": 1, "lifecycle_phase": "in_progress", "lifecycle_sequence": 0, "created_at": now, "updated_at": now,
		"lease_expires_at": lease, "listen_producer_token": p.token}
	due := now.Add(b.Timeout)
	wake := row{"kind": "listen_quiet_check", "status": "waiting_quiet", "uid": b.Owner, "conversation_id": b.Conversation,
		"quiet_timeout_seconds": b.Timeout.Seconds(), "dispatch_generation": 1, "due_at": due, "reconcile_after_at": due,
		"created_at": now, "updated_at": now}
	if err = tx.Create(s.recording, session); err != nil {
		return err
	}
	if err = tx.Create(s.conversation, capture); err != nil {
		return err
	}
	if err = tx.Create(s.job, wake); err != nil {
		return err
	}
	return dirtyHome(tx, b)
}

// chooseSealer is record_seal_account.choose. The row already meets
// config.record_seal_owner.sealable. The pusher queues the seal when it
// registers the first upload.
func (p *Producer) chooseSealer(tx *docstore.Tx, capture row) error {
	if !p.fresh().svc.Fresh.goSeals(p.binding.Owner) {
		return nil
	}
	blocked, err := sealBlocked(tx, p.binding.Owner)
	if err == nil && !blocked {
		capture["record_seal_engine"] = "go"
	}
	return err
}

// sealBlocked is record_seal_account.blocked for what privacy has not read yet:
// workerd seals nothing under a legal hold or a stopped builder.
func sealBlocked(tx *docstore.Tx, uid string) (bool, error) {
	hold, err := optional(tx, "legal_holds", uid)
	if err != nil || (hold != nil && hold["active"] != false) {
		return true, err
	}
	ref, err := docstore.Doc("users", uid, "conversation_v3_leases", "builder")
	if err != nil {
		return true, err
	}
	var builder row
	if _, err = tx.Get(ref, &builder); err != nil {
		return true, err
	}
	for _, key := range []string{"paused", "guarded", "v3_blocked_head", "v3_size_quarantine", "v3_set_aside_reason", "v3_blocked_count", "v3_blocked_reason", "v3_blocked_since", "v3_backoff_until"} {
		if pyvalue.Truthy(builder[key]) {
			return true, nil
		}
	}
	return false, nil
}

func dirtyHome(tx *docstore.Tx, b Binding) error {
	link, err := docstore.Doc("users", b.Owner, "episode_links", b.Conversation)
	if err != nil {
		return err
	}
	control, err := docstore.Doc("users", b.Owner, "episode_links", "home_feed_control")
	if err != nil {
		return err
	}
	if err = tx.Merge(link, row{"home_dirty": true}); err != nil {
		return err
	}
	return tx.Merge(control, row{"ready": false, "generation": homeVersion()})
}
