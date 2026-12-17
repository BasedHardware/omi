// Package accountdeletionstore owns the dark account erasure adapter.
package accountdeletionstore

import (
	"context"
	"crypto/rand"
	"errors"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/accountdeletion"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Store requires the marker and user tree on the same Firestore plane.
type Store struct {
	DB     *docstore.Store
	Clock  clock.Clock
	Mirror Mirror
}

const (
	day     = 24 * time.Hour
	lease   = 5 * time.Minute
	pending = "pending_deletion"
	// maxAttempts bounds Go claims of one job, including attempts whose worker
	// died before Finish. At the bound the Go unit refuses the job for good
	// (ErrDeadLettered) and records go_dead_lettered_at. The shared wipe_status
	// stays "failed", so the owner stays fenced and Python's reconciler, which
	// never makes an accepted deletion terminal, keeps its backoff retries.
	maxAttempts = 5
)

// Request joins existing grace without extending it or reviving a stale job.
func (s Store) Request(ctx context.Context, c apix.Call, in api.Admission) (api.Schedule, error) {
	uid := c.Tenant()
	days := in.WindowDays
	if !in.Grace || in.EraseNow {
		days = 0
	}
	if days < 0 || days > 365 {
		return api.Schedule{}, api.ErrInactive
	}
	var out api.Schedule
	job := rand.Text()
	err := s.DB.ChangeDeletion(ctx, c, func(d docstore.DeletionState) (map[string]any, map[string]any, error) {
		if !d.HoldClear() {
			return nil, nil, api.ErrHeld
		}
		now := s.Clock.Now().UTC().Truncate(time.Microsecond)
		m := d.Marker
		if m != nil && m["wipe_status"] != "cancelled" {
			if !valid(m, uid) || m["wipe_status"] != pending {
				return nil, nil, api.ErrInactive
			}
			out.Job = field[string](m["wipe_job_id"])
			out.Due = field[time.Time](m["wipe_due_at"])
			if days > 0 || !now.Before(out.Due) {
				return nil, nil, nil
			}
			// Promote a pending grace request without invalidating its scheduled job.
			out.Due = now
			m["wipe_due_at"] = now
			m["wipe_queued_at"] = now
			m["wipe_requested_erase_now"] = true
			m["go_window_days"] = int64(0)
			return m, nil, nil
		}
		out = api.Schedule{Job: job, Due: now.Add(time.Duration(days) * day)}
		return map[string]any{
			"uid": uid, "wipe_status": pending, "wipe_job_id": job, "wipe_due_at": out.Due,
			"wipe_intent_at": now, "wipe_queued_at": now, "wipe_requested_erase_now": days == 0,
			"go_grace": true, "go_window_days": int64(days),
		}, nil, nil
	})
	if err != nil {
		return api.Schedule{}, err
	}
	return out, nil
}

func valid(m map[string]any, uid string) bool {
	job := field[string](m["wipe_job_id"])
	due := field[time.Time](m["wipe_due_at"])
	start := field[time.Time](m["wipe_intent_at"])
	days, ok := m["go_window_days"].(int64)
	if !ok || days < 0 || days > 365 || m["go_grace"] != true || m["uid"] != uid || job == "" || start.IsZero() {
		return false
	}
	if days == 0 {
		return m["wipe_requested_erase_now"] == true && !due.Before(start) && due.Equal(field[time.Time](m["wipe_queued_at"]))
	}
	return m["wipe_requested_erase_now"] == false && due.Equal(start.Add(time.Duration(days)*day))
}

// Cancel can win only before the scheduled instant.
func (s Store) Cancel(ctx context.Context, c apix.Call, job string) error {
	uid := c.Tenant()
	return s.DB.ChangeDeletion(ctx, c, func(d docstore.DeletionState) (map[string]any, map[string]any, error) {
		m := d.Marker
		if !valid(m, uid) || m["wipe_job_id"] != job || m["wipe_status"] != pending {
			return nil, nil, api.ErrInactive
		}
		now := s.Clock.Now()
		due := field[time.Time](m["wipe_due_at"])
		if !now.Before(due) {
			return nil, nil, api.ErrExpired
		}
		m["wipe_status"] = "cancelled"
		m["cancelled_at"] = now
		return m, nil, nil
	})
}

// deletionLive scopes only deletion transactions to the resolved owner.
// The original call still controls cancellation and retains its principal.
type deletionLive struct {
	docstore.Live
	owner string
}

func (l deletionLive) Tenant() string { return l.owner }

func taskCall(c apix.Call) bool {
	return c.Tenant() == "" && c.Principal().Class == apix.AuthInternalOIDC
}

// Claim serializes with Python workers via Redis and binds a fresh Firestore gate.
func (s Store) Claim(ctx context.Context, c apix.Call, job string) (api.Claim, error) {
	uid := c.Tenant()
	if err := c.Err(); err != nil {
		return api.Claim{}, err
	}
	if taskCall(c) && job != "" {
		owner, err := s.DB.DeletionOwner(ctx, job)
		if err != nil {
			return api.Claim{}, err
		}
		uid = owner
	}
	if uid == "" || job == "" {
		return api.Claim{}, api.ErrInactive
	}
	a := api.Claim{Owner: uid, Job: job, Token: rand.Text()}
	if s.Mirror == nil {
		return api.Claim{}, errors.New("missing redis mirror")
	}
	if err := s.Mirror.Acquire(ctx, uid, a.Token); err != nil {
		return api.Claim{}, err
	}
	var deadLettered bool
	err := s.DB.ChangeDeletion(ctx, deletionLive{c, uid}, func(d docstore.DeletionState) (map[string]any, map[string]any, error) {
		now := s.Clock.Now()
		deadLettered = false
		if err := eligible(d, uid, job, now); err != nil {
			if !errors.Is(err, api.ErrDeadLettered) || d.Marker["go_dead_lettered_at"] != nil {
				return nil, nil, err
			}
			// The last attempt died before Finish: record it as failed here, so
			// the job reaches the state Python's failed-lane reconciler retries.
			deadLettered = true
			return deadLetter(d, now)
		}
		m := d.Marker
		m["go_wipe_attempts"] = field[int64](m["go_wipe_attempts"]) + 1
		m["wipe_status"] = "running"
		m["go_lease"] = a.Token
		m["wipe_updated_at"] = now
		return m, map[string]any{"schema_version": "legal_hold_deletion_gate.v1", "kind": "account_deletion", "uid": uid, "state": "running", "token": a.Token, "started_at": now, "expires_at": now.Add(lease)}, nil
	})
	if err == nil && deadLettered {
		err = api.ErrDeadLettered
	}
	if err != nil {
		return api.Claim{}, errors.Join(err, s.Mirror.Release(ctx, uid, a.Token))
	}
	return a, nil
}

// deadLetter closes an expired final attempt as failed: the marker carries the
// fields Python's reconciler backs off on and the gate stops claiming the run.
func deadLetter(d docstore.DeletionState, now time.Time) (map[string]any, map[string]any, error) {
	m, g := d.Marker, d.Gate
	if m["wipe_status"] == "running" {
		m["wipe_attempts"] = field[int64](m["wipe_attempts"]) + 1
		m["wipe_failed_at"] = now
		m["wipe_status"] = "failed"
		delete(m, "go_lease")
		if g != nil {
			g["state"] = "failed"
			g["finished_at"] = now
			g["expires_at"] = now
		}
	}
	m["wipe_updated_at"] = now
	m["go_dead_lettered_at"] = now
	return m, g, nil
}

func eligible(d docstore.DeletionState, uid, job string, now time.Time) error {
	m, g := d.Marker, d.Gate
	if !valid(m, uid) || m["wipe_job_id"] != job {
		return api.ErrInactive
	}
	if m["wipe_status"] == "completed" {
		return api.ErrCompleted
	}
	switch m["wipe_status"] {
	case pending, "failed":
		if g != nil && (g["uid"] != uid || g["schema_version"] != "legal_hold_deletion_gate.v1" || g["remote_inflight"] == true || (g["state"] != "completed" && g["state"] != "failed")) {
			return api.ErrBusy
		}
	case "running":
		until := field[time.Time](g["expires_at"])
		if field[string](g["token"]) == "" || until.IsZero() || now.Before(until) || g["token"] != m["go_lease"] || g["kind"] != "account_deletion" || g["uid"] != uid || g["state"] != "running" || g["remote_inflight"] == true {
			return api.ErrBusy
		}
	default:
		return api.ErrInactive
	}
	// After the busy checks, so a live final attempt is never closed under its worker.
	if field[int64](m["go_wipe_attempts"]) >= maxAttempts {
		return api.ErrDeadLettered
	}
	due := field[time.Time](m["wipe_due_at"])
	if now.Before(due) {
		return api.ErrEarly
	}
	if !d.HoldClear() {
		return api.ErrHeld
	}
	return nil
}

func (s Store) update(ctx context.Context, c apix.Call, a api.Claim, phase string) error {
	uid := a.Owner
	if uid == "" || (c.Tenant() != uid && !taskCall(c)) {
		return api.ErrInactive
	}
	if err := s.Mirror.Renew(ctx, uid, a.Token); err != nil {
		return err
	}
	return s.DB.ChangeDeletion(ctx, deletionLive{c, uid}, func(d docstore.DeletionState) (map[string]any, map[string]any, error) {
		now := s.Clock.Now()
		if !valid(d.Marker, uid) || !d.OwnsDeletion(uid, a.Job, a.Token, now) {
			return nil, nil, api.ErrBusy
		}
		d.Marker["wipe_updated_at"] = now
		d.Marker["wipe_status"] = phase
		d.Gate["state"] = phase
		d.Gate["expires_at"] = now.Add(lease)
		if phase != "running" {
			d.Gate["finished_at"] = now
			delete(d.Marker, "go_lease")
		}
		if phase == "failed" {
			// Python's reconciler backs off on these two fields.
			d.Marker["wipe_failed_at"] = now
			d.Marker["wipe_attempts"] = field[int64](d.Marker["wipe_attempts"]) + 1
			if field[int64](d.Marker["go_wipe_attempts"]) >= maxAttempts {
				d.Marker["go_dead_lettered_at"] = now
			}
		}
		return d.Marker, d.Gate, nil
	})
}

// Finish never clears the fence, even after failure.
func (s Store) Finish(ctx context.Context, c apix.Call, a api.Claim, success bool) error {
	phase := "failed"
	if success {
		phase = "completed"
	}
	err := s.update(ctx, c, a, phase)
	return errors.Join(err, s.Mirror.Release(ctx, a.Owner, a.Token))
}

func field[T any](v any) T {
	if x, ok := v.(T); ok {
		return x
	}
	var zero T
	return zero
}
