package userstailstore

import (
	"context"
	"crypto/rand"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

var errInFlight = errors.New("object deletion in flight")

const purgeKind = "explicit_memory_deletion"

func checkHold(row doc) error {
	if (docstore.DeletionState{Hold: row}).HoldClear() {
		return nil
	}
	if row["active"] == true && row["schema_version"] == "legal_hold.v1" && (row["issuer"] == "admin" || row["issuer"] == "legal_hold_service") {
		return errHeld
	}
	return errUnsupported
}

func (r *purgeRun) acquire(ctx context.Context, token string) error {
	now := r.Clock.Now()
	return r.fenced(ctx, func(tx *docstore.Tx) error {
		var hold, gate doc
		if _, err := tx.Get(r.hold, &hold); err != nil {
			return err
		}
		if err := checkHold(hold); err != nil {
			return err
		}
		if _, err := tx.Get(r.gate, &gate); err != nil {
			return err
		}
		if err := r.gateAvailable(gate, now); err != nil {
			return err
		}
		// Keep the obligation pending until the accepted cascade is available.
		if r.kind == "erasure" {
			return errUnsupported
		}
		fields := doc{"schema_version": "legal_hold_deletion_gate.v1", "uid": r.owner.uid, "kind": r.gateKind(),
			"token": token, "state": "running", "started_at": now, "finished_at": nil}
		if r.kind != "session_audio" {
			fields["expires_at"] = now.Add(10 * time.Second)
		} else if r.DeleteChunks == nil {
			fields["audio_recover_at"] = now.Add(90 * time.Second)
		}
		return tx.Set(r.gate, fields)
	})
}

func (r *purgeRun) gateOwner(tx *docstore.Tx, token string) (doc, error) {
	var gate doc
	if _, err := tx.Get(r.gate, &gate); err != nil {
		return nil, err
	}
	if gate["uid"] != r.owner.uid || gate["kind"] != r.gateKind() || gate["token"] != token || gate["state"] != "running" {
		return nil, errSuperseded
	}
	return gate, nil
}

func (r *purgeRun) erase(ctx context.Context, token string, fn func(*docstore.Tx) error) error {
	return r.fenced(ctx, func(tx *docstore.Tx) error {
		var hold doc
		if _, err := tx.Get(r.hold, &hold); err != nil {
			return err
		}
		if err := checkHold(hold); err != nil {
			return err
		}
		if _, err := r.gateOwner(tx, token); err != nil {
			return err
		}
		return fn(tx)
	})
}

// Poll with read-only snapshots so a waiter does not hold up the gate release.
func (r *purgeRun) acquireUnit(ctx context.Context, token string) error {
	budget := 30 * time.Second
	if r.kind == "erasure" {
		budget = 45 * time.Second
	}
	deadline := r.Clock.Now().Add(budget)
	delay := 100 * time.Millisecond
	err := r.acquire(ctx, token)
	if errors.Is(err, errInFlight) && r.kind == "batch_purge" {
		if e := r.settle(ctx); e != nil {
			return e
		}
		err = r.acquire(ctx, token)
	}
	for errors.Is(err, errBusy) {
		budget = min(budget, deadline.Sub(r.Clock.Now()))
		if budget <= 0 {
			return errBusy
		}
		rows, e := r.lookup(ctx, []docstore.Ref{r.gate})
		if e != nil {
			return e
		}
		gate := rows[0].Fields
		if r.gateAvailable(gate, r.Clock.Now()) == nil {
			var jitter [1]byte
			rand.Read(jitter[:])
			pause := min(budget, time.Duration(jitter[0])*100*time.Millisecond/256)
			if e = r.wait(ctx, pause); e != nil {
				return e
			}
			budget -= pause
			err = r.acquire(ctx, token)
			continue
		}
		if gate["kind"] != purgeKind {
			return errBusy
		}
		pause := min(delay, budget)
		if e = r.wait(ctx, pause); e != nil {
			return e
		}
		budget -= pause
		delay = min(500*time.Millisecond, delay*2)
	}
	return err
}

func (r *purgeRun) unit(ctx context.Context, fn func(context.Context, string) error) error {
	if r.expired() {
		return errCheckpoint
	}
	token := r.Token()
	if token == "" {
		return errUnsupported
	}
	if err := r.acquireUnit(ctx, token); err != nil {
		return err
	}
	body, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	err := r.fenced(body, func(tx *docstore.Tx) error { return r.renew(tx, nil) })
	if err == nil {
		err = fn(body, token)
	}
	state := "completed"
	if err != nil {
		state = "failed"
	}
	releaseErr := r.fenced(ctx, func(tx *docstore.Tx) error {
		gate, e := r.gateOwner(tx, token)
		if e != nil {
			return e
		}
		if gate["remote_inflight"] == true {
			return errInFlight
		}
		return tx.Update(r.gate, doc{"state": state, "finished_at": r.Clock.Now()})
	})
	if releaseErr != nil || err != nil {
		return errors.Join(err, releaseErr)
	}
	return r.wait(ctx, 600*time.Millisecond)
}

func (r *purgeRun) wait(ctx context.Context, d time.Duration) error {
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-r.Clock.After(d):
		return nil
	}
}

func (r *purgeRun) gateAvailable(gate doc, now time.Time) error {
	if gate == nil {
		return nil
	}
	started := field[time.Time](gate, "started_at")
	expires := field[time.Time](gate, "expires_at")
	if gate["schema_version"] != "legal_hold_deletion_gate.v1" || gate["uid"] != r.owner.uid ||
		started.IsZero() || gate["expires_at"] != nil && expires.IsZero() ||
		field[string](gate, "token") == "" || field[string](gate, "kind") == "" {
		return errUnsupported
	}
	switch gate["state"] {
	case "completed", "failed":
		return nil
	case "running":
		if gate["remote_inflight"] == true {
			return errInFlight
		}
		if !expires.IsZero() && !expires.After(now) || now.Sub(started) >= 6*time.Hour {
			return nil
		}
		switch gate["kind"] {
		case "audio_conversation_deletion", "retention_cleanup", purgeKind:
			return errBusy
		}
	}
	return errUnsupported
}

func (r *purgeRun) gateKind() string {
	if r.kind == "session_audio" {
		return "audio_conversation_deletion"
	}
	return purgeKind
}
