// Package listenbatch creates or resumes a fenced mobile batch recording.
// It never admits a live vendor.
package listenbatch

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"math"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

// Binding comes from authenticated, server-side admission, never raw query parameters.
type Binding struct {
	Owner, Conversation, Recording, Origin, Device string
	Policy                                         rules.BatchPolicy
	Generation                                     int64
	Grace, Timeout                                 time.Duration
	proof                                          *proof
}

// Producer is private to a single authenticated socket. The caller must
// resolve policy and provision its original-frame sink before claiming.
type Producer struct {
	binding Binding
	token   string
	docs    *docstore.Store
	redis   *redisx.Client
	missed  func()
	clock   clock.Clock
}

const field = "listen_batch_producer"

// New refuses missing authorities before any read or ownership change.
func New(b Binding, docs *docstore.Store, redis *redisx.Client, wall clock.Clock, missed func()) (*Producer, error) {
	if !b.Policy.Eligible() || b.Owner == "" || b.Conversation == "" || b.Recording == "" || b.Origin == "" || b.Device == "" ||
		b.Generation < 0 || b.Grace < time.Second || b.Grace > 120*time.Second || b.Timeout < time.Second || b.Timeout > 4*time.Hour ||
		docs == nil || redis == nil || wall == nil || missed == nil {
		return nil, listen.ErrBatchFenced
	}
	return &Producer{binding: b, token: randomID(), docs: docs, redis: redis, clock: wall, missed: missed}, nil
}

type owner string

func (o owner) Tenant() string { return string(o) }
func (owner) Err() error       { return nil }

type row = map[string]any

type snapshot struct {
	user                             row
	generation                       int64
	conversation, recording, job     docstore.Ref
	capture, session, producer, wake row
	zone                             *time.Location
}

func get[T any](r row, key string) T {
	if v, ok := r[key].(T); ok {
		return v
	}
	var zero T
	return zero
}

func load(tx *docstore.Tx, required bool, collection, id string, parts ...string) (docstore.Ref, row, error) {
	ref, err := docstore.Doc(collection, id, parts...)
	if err != nil {
		return ref, nil, err
	}
	var data row
	exists, err := tx.Get(ref, &data)
	if err == nil && required != exists {
		return ref, nil, listen.ErrBatchFenced
	}
	return ref, data, err
}

func protected(r row) bool {
	level, ok := r["data_protection_level"]
	return !ok || level == "enhanced" || level == "standard"
}

func (s *snapshot) privacy(tx *docstore.Tx, b Binding, now time.Time) error {
	_, user, err := load(tx, true, "users", b.Owner)
	if err != nil {
		return err
	}
	if !protected(user) || user["migration_status"] != nil || user["private_cloud_sync_enabled"] != true {
		return listen.ErrBatchFenced
	}
	s.user = user
	zone, ok := user["time_zone"].(string)
	if !ok || zone == "" || zone == "Local" {
		return listen.ErrBatchFenced
	}
	s.zone, err = time.LoadLocation(zone)
	if err != nil {
		return listen.ErrBatchFenced
	}
	sum := sha256.Sum256([]byte(b.Owner))
	ref, err := docstore.Doc("batch_pipeline_privacy", hex.EncodeToString(sum[:]))
	if err != nil {
		return err
	}
	// Python's live_walk treats a missing document or absent generation as
	// generation zero. A failed read or malformed value is never that proof.
	var policy row
	if _, err = tx.Get(ref, &policy); err != nil {
		return err
	}
	generation, present := policy["generation"]
	if !present {
		generation = int64(0)
	}
	s.generation, ok = generation.(int64)
	if !ok || s.generation < 0 || (b.Generation >= 0 && s.generation != b.Generation) || !clearFields(policy, "blocked", "purging") {
		return listen.ErrBatchFenced
	}
	if err = checkDeletionGate(tx, b.Owner, now); err != nil {
		return err
	}
	_, _, err = load(tx, false, "users", b.Owner, "deleted_conversations", b.Conversation)
	return err
}

// The legal-hold collection retains historical operation receipts. Mirror
// legal_holds._validated_gate and _gate_blocks in the very same transaction.
func checkDeletionGate(tx *docstore.Tx, uid string, now time.Time) error {
	ref, err := docstore.Doc("legal_hold_deletion_gates", uid)
	if err != nil {
		return err
	}
	var g row
	exists, err := tx.Get(ref, &g)
	if err != nil || !exists {
		return err
	}
	started, valid := g["started_at"].(time.Time)
	expires, hasExpiry := g["expires_at"].(time.Time)
	if !valid || g["schema_version"] != "legal_hold_deletion_gate.v1" || g["uid"] != uid ||
		strings.TrimSpace(get[string](g, "kind")) == "" || strings.TrimSpace(get[string](g, "token")) == "" ||
		(g["expires_at"] != nil && !hasExpiry) {
		return listen.ErrBatchFenced
	}
	switch g["state"] {
	case "completed", "failed":
		return nil
	case "running":
		if g["kind"] == "external_data_write" {
			return nil
		}
		if g["remote_inflight"] != nil && g["remote_inflight"] != false {
			return listen.ErrBatchFenced
		}
		if hasExpiry && !now.Before(expires) || now.Sub(started) >= 6*time.Hour {
			return nil
		}
	}
	return listen.ErrBatchFenced
}

func clearFields(r row, fields ...string) bool {
	for _, key := range fields {
		if v := r[key]; v != nil && v != false && v != "" {
			return false
		}
	}
	return true
}

func (s *snapshot) read(tx *docstore.Tx, b Binding, now time.Time) error {
	if err := s.privacy(tx, b, now); err != nil {
		return err
	}
	var err error
	s.conversation, s.capture, err = load(tx, true, "users", b.Owner, "conversations", b.Conversation)
	if err != nil {
		return err
	}
	s.recording, s.session, err = load(tx, true, "users", b.Owner, "recording_sessions", b.Recording)
	if err != nil {
		return err
	}
	id := finalization.QuietID(finalization.Ref{Owner: b.Owner, ID: b.Conversation})
	s.job, s.wake, err = load(tx, true, "conversation_finalization_jobs", id)
	if err != nil {
		return err
	}
	s.producer = get[row](s.capture, field)
	if b.proof != nil {
		if err := s.revalidate(tx, b, now); err != nil {
			return err
		}
	}
	if !s.valid(b) {
		return listen.ErrBatchFenced
	}
	return nil
}

func (s *snapshot) valid(b Binding) bool {
	c, p, r, j := s.capture, s.producer, s.session, s.wake
	external := get[row](c, "external_data")
	return c["id"] == b.Conversation && c["record_lane_owner"] == "batch_live_v1" && (c["server_batch_only"] == true || external["server_batch_only"] == true) &&
		c["private_cloud_sync_enabled"] == true && protected(c) && c["status"] == "in_progress" && c["language"] == "en" &&
		c["source"] == b.Policy.Source && c["client_platform"] == b.Policy.Platform && c["client_device_id"] == b.Device &&
		clearFields(c, "deleted", "discarded", "deferred", "is_locked", "finalization_job_id", "uses_custom_stt", "sync_merged_into",
			"server_batch_audio_closed", "listen_finalization_requires_byok", "listen_preview_batch_custody") &&
		clearFields(external, "calendar_meeting_context", "calendar_event_id", "onboarding_session_id", "listen_preview_batch_custody") &&
		external["recording_session_id"] == b.Recording && external["recording_origin_id"] == b.Origin &&
		p["version"] == int64(1) && p["origin_id"] == b.Origin && p["recording_session_id"] == b.Recording &&
		r["recording_session_id"] == b.Recording && r["uid"] == b.Owner && r["conversation_id"] == b.Conversation && r["lifecycle_phase"] == "in_progress" &&
		get[string](p, "token") != "" && r["listen_producer_token"] == p["token"] &&
		j["uid"] == b.Owner && j["conversation_id"] == b.Conversation && j["kind"] == "listen_quiet_check" &&
		j["status"] == "waiting_quiet" && get[int64](j, "dispatch_generation") > 0 &&
		!get[time.Time](j, "due_at").IsZero() && !get[time.Time](j, "reconcile_after_at").IsZero()
}

func (p *Producer) transaction(ctx context.Context, watched bool, apply func(*docstore.Tx, *snapshot, time.Time) error) error {
	b := p.binding
	commit := func() error {
		return p.docs.Fenced(ctx, owner(b.Owner), b.Owner, func(tx *docstore.Tx) error {
			var s snapshot
			if err := s.read(tx, b, p.clock.Now()); err != nil {
				return err
			}
			return apply(tx, &s, p.clock.Now().UTC())
		})
	}
	var err error
	if watched {
		err = bracket(ctx, p.redis, b.Owner+":"+b.Conversation, p.missed, commit)
	} else {
		err = commit()
	}
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return listen.ErrOwnerDeleting
	}
	return err
}

// Token identifies this producer for the custody barrier. It never goes to the client.
func (p *Producer) Token(listen.Session) string { return p.token }

// Claim creates an absent binding or resumes a drained one. Never steal an expired active
// producer: expiry alone says nothing about custody of its last frames.
func (p *Producer) Claim(ctx context.Context, _ listen.Session) error {
	if p.fresh() != nil {
		return p.create(ctx)
	}
	return p.transaction(ctx, true, p.claim)
}

func (p *Producer) claim(tx *docstore.Tx, s *snapshot, now time.Time) error {
	b := p.binding
	if !s.claimable(b, now) {
		return listen.ErrBatchFenced
	}
	boundary := get[time.Time](s.producer, "boundary_at")
	lease := now.Add(300 * time.Second)
	next := p.active(lease, boundary)
	if err := tx.Update(s.conversation, row{field: next, "external_data.recording_session_id": b.Recording}); err != nil {
		return err
	}
	return tx.Update(s.recording, row{"lease_expires_at": lease, "listen_producer_token": p.token, "updated_at": now})
}

func (s *snapshot) claimable(b Binding, now time.Time) bool {
	prev := s.producer
	end := s.speechClock()
	boundary := get[time.Time](prev, "boundary_at")
	if prev["phase"] != "disconnected" || prev["drained"] != true || !get[time.Time](prev, "deadline_at").After(now) ||
		!boundary.After(now) || end.IsZero() || end.After(now) || !s.hasAudio() ||
		!s.recordingWindow(now, end, b.Timeout, boundary) {
		return false
	}
	return b.proof == nil || b.proof.previous == prev["token"]
}

// Python uses the typed span even for a point stamped at creation.
// For a legacy row accept only the unambiguous finished_at fallback.
func (s *snapshot) speechClock() time.Time {
	c := s.capture
	if c["recorded_start"] != nil || c["recorded_end"] != nil {
		start, end := get[time.Time](c, "recorded_start"), get[time.Time](c, "recorded_end")
		if start.IsZero() || end.Before(start) {
			return time.Time{}
		}
		return end
	}
	if c["last_speech_at"] != nil {
		return time.Time{}
	}
	return get[time.Time](c, "finished_at")
}

// Restrict this subset to the existing authoritative recording window.
// A bound copied from another generation must never extend the four-hour cap.
func (s *snapshot) recordingWindow(now, end time.Time, timeout time.Duration, boundary time.Time) bool {
	start := get[time.Time](s.capture, "started_at")
	audioEnd := get[float64](s.capture, "server_batch_audio_end")
	return !start.IsZero() && !end.Before(start) && !boundary.After(start.Add(4*time.Hour)) && !boundary.After(s.midnight(start)) &&
		audioEnd > float64(now.Add(-timeout).UnixMicro())/1e6 && audioEnd <= float64(now.UnixMicro())/1e6
}

// A timezone change between sockets can shorten the previous boundary.
func (s *snapshot) midnight(start time.Time) time.Time {
	year, month, day := start.In(s.zone).Date()
	return time.Date(year, month, day+1, 0, 0, 0, 0, s.zone)
}

func (s *snapshot) hasAudio() bool {
	start, ok := s.capture["server_batch_audio_start"].(float64)
	end, valid := s.capture["server_batch_audio_end"].(float64)
	return ok && valid && s.capture["has_content"] == true && start < end && !math.IsInf(start, 0) && !math.IsInf(end, 0)
}

func (p *Producer) owns(s *snapshot, now time.Time) bool {
	return s.producer["token"] == p.token && s.producer["phase"] == "active" &&
		get[time.Time](s.producer, "lease_expires_at").After(now)
}

// Check renews only the two lease clocks. These are unwatched by Python.
func (p *Producer) Check(ctx context.Context, _ listen.Session, renew bool) error {
	return p.transaction(ctx, false, func(tx *docstore.Tx, s *snapshot, now time.Time) error {
		if !p.owns(s, now) || !get[time.Time](s.producer, "boundary_at").After(now) {
			return listen.ErrBatchFenced
		}
		if !renew {
			return nil
		}
		lease := now.Add(300 * time.Second)
		if err := tx.Update(s.conversation, row{field + ".lease_expires_at": lease}); err != nil {
			return err
		}
		return tx.Update(s.recording, row{"lease_expires_at": lease, "updated_at": now})
	})
}

// Expire relinquishes only this socket's two lease clocks on failure.
// Python may retry an expired active producer. Neither an expiry nor a
// partial upload is proof of drain, so leave phase, wake and WAL untouched.
func (p *Producer) Expire(ctx context.Context, _ listen.Session) error {
	return p.transaction(ctx, false, func(tx *docstore.Tx, s *snapshot, now time.Time) error {
		if !p.owns(s, now) {
			return listen.ErrBatchFenced
		}
		if err := tx.Update(s.conversation, row{field + ".lease_expires_at": now}); err != nil {
			return err
		}
		return tx.Update(s.recording, row{"lease_expires_at": now, "updated_at": now})
	})
}

// Disconnect publishes the drain and moves an outstanding quiet check
// earlier in the same transaction. It never closes the logical archive.
func (p *Producer) Disconnect(ctx context.Context, _ listen.Session, dropped time.Time, terminal bool) error {
	return p.transaction(ctx, true, func(tx *docstore.Tx, s *snapshot, now time.Time) error {
		if !p.owns(s, now) {
			return listen.ErrBatchFenced
		}
		finish := s.speechClock()
		if finish.IsZero() {
			return listen.ErrBatchFenced
		}
		boundary := p.closeBoundary(s)
		end := rules.DisconnectDeadline(now, dropped, finish.Add(p.binding.Timeout), boundary, p.binding.Grace, terminal, s.hasAudio())
		phase := "disconnected"
		if !end.After(now) {
			phase = "ended"
		}
		s.producer["phase"], s.producer["deadline_at"], s.producer["drained"] = phase, end, true
		patch := row{field: s.producer}
		// A fresh sealed socket with no input is terminal. Only the quiet worker
		// may retire it, after checking lease expiry and storage emptiness.
		if p.fresh() != nil && s.noBounds() && s.capture["server_batch_audio_received"] == false {
			patch["server_batch_audio_closed"] = true
		}
		if err := tx.Update(s.conversation, patch); err != nil {
			return err
		}
		if err := tx.Update(s.recording, row{"lease_expires_at": now, "updated_at": now}); err != nil {
			return err
		}
		if !end.Before(get[time.Time](s.wake, "due_at")) {
			return nil
		}
		generation := get[int64](s.wake, "dispatch_generation")
		if generation == math.MaxInt64 {
			return listen.ErrBatchFenced
		}
		return tx.Update(s.job, row{"dispatch_generation": generation + 1, "due_at": end, "reconcile_after_at": end, "updated_at": now})
	})
}

func (p *Producer) closeBoundary(s *snapshot) time.Time {
	boundary := get[time.Time](s.producer, "boundary_at")
	if p.fresh() != nil && s.hasAudio() {
		// Packet start may precede the create instant. Shorten the producer
		// window in the watched transaction, never in archive publication.
		start := get[time.Time](s.capture, "started_at")
		for _, capAt := range []time.Time{start.Add(4 * time.Hour), s.midnight(start)} {
			if capAt.Before(boundary) {
				boundary = capAt
			}
		}
		s.producer["boundary_at"] = boundary
	}
	return boundary
}
