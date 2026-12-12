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
	grace   = 14 * 24 * time.Hour
	lease   = 5 * time.Minute
	pending = "pending_deletion"
)

// Request joins existing grace without extending it or reviving a stale job.
func (s Store) Request(ctx context.Context, c apix.Call) (api.Schedule, error) {
	uid := c.Tenant()
	var out api.Schedule
	job := rand.Text()
	err := s.DB.ChangeDeletion(ctx, c, func(d docstore.DeletionState) (map[string]any, map[string]any, error) {
		if !d.HoldClear() {
			return nil, nil, api.ErrHeld
		}
		m := d.Marker
		if m != nil && m["wipe_status"] != "cancelled" {
			if !valid(m, uid) || m["wipe_status"] != pending {
				return nil, nil, api.ErrInactive
			}
			out.Job = field[string](m["wipe_job_id"])
			out.Due = field[time.Time](m["wipe_due_at"])
			return nil, nil, nil
		}
		now := s.Clock.Now().UTC().Truncate(time.Microsecond)
		out = api.Schedule{Job: job, Due: now.Add(grace)}
		return map[string]any{"uid": uid, "wipe_status": pending, "wipe_job_id": job, "wipe_due_at": out.Due, "wipe_intent_at": now, "wipe_queued_at": now, "wipe_requested_erase_now": false, "go_grace": true}, nil, nil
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
	return m["go_grace"] == true && m["uid"] == uid && job != "" && !start.IsZero() && due.Equal(start.Add(grace))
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

// Claim serializes with Python workers via Redis and binds a fresh Firestore gate.
func (s Store) Claim(ctx context.Context, c apix.Call, job string) (api.Claim, error) {
	uid := c.Tenant()
	if err := c.Err(); err != nil {
		return api.Claim{}, err
	}
	if uid == "" || job == "" {
		return api.Claim{}, api.ErrInactive
	}
	a := api.Claim{Job: job, Token: rand.Text()}
	if s.Mirror == nil {
		return api.Claim{}, errors.New("missing redis mirror")
	}
	if err := s.Mirror.Acquire(ctx, uid, a.Token); err != nil {
		return api.Claim{}, err
	}
	err := s.DB.ChangeDeletion(ctx, c, func(d docstore.DeletionState) (map[string]any, map[string]any, error) {
		now := s.Clock.Now()
		if err := eligible(d, uid, job, now); err != nil {
			return nil, nil, err
		}
		m := d.Marker
		m["wipe_status"] = "running"
		m["go_lease"] = a.Token
		m["wipe_updated_at"] = now
		return m, map[string]any{"schema_version": "legal_hold_deletion_gate.v1", "kind": "account_deletion", "uid": uid, "state": "running", "token": a.Token, "started_at": now, "expires_at": now.Add(lease)}, nil
	})
	if err != nil {
		return api.Claim{}, errors.Join(err, s.Mirror.Release(ctx, uid, a.Token))
	}
	return a, nil
}

func eligible(d docstore.DeletionState, uid, job string, now time.Time) error {
	m, g := d.Marker, d.Gate
	if !valid(m, uid) || m["wipe_job_id"] != job {
		return api.ErrInactive
	}
	switch m["wipe_status"] {
	case "completed":
		return api.ErrCompleted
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
	uid := c.Tenant()
	if err := s.Mirror.Renew(ctx, uid, a.Token); err != nil {
		return err
	}
	return s.DB.ChangeDeletion(ctx, c, func(d docstore.DeletionState) (map[string]any, map[string]any, error) {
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
	return errors.Join(err, s.Mirror.Release(ctx, c.Tenant(), a.Token))
}

func field[T any](v any) T {
	if x, ok := v.(T); ok {
		return x
	}
	var zero T
	return zero
}
