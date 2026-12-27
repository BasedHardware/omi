package docstore

import (
	"context"
	"errors"
	"time"

	"cloud.google.com/go/firestore"
)

// The session erase gate keeps a legal hold from landing while a Go worker erases session data.
// Only hold placement checks it (backend/database/legal_holds.py), so it never blocks a user's
// writes. It has the shape of legal_hold_deletion_gates.
const (
	eraseGateCollection = "go_session_erase_gates"
	eraseGateSchema     = "legal_hold_deletion_gate.v1"
	eraseGateKind       = "go_session_erase"
	// EraseGateLife must stay well above the longest slice of work done under one gate.
	EraseGateLife = 20 * time.Second
	// A gate that claims to last longer is malformed. The margin covers clock skew.
	maxEraseGateLife = time.Minute
)

// ErrEraseGateBusy means another slice of work for the owner has not finished or expired.
var ErrEraseGateBusy = errors.New("docstore: session erase gate is busy")

var errHoldAuthority = errors.New("docstore: invalid legal hold")

// AcquireEraseGate takes the owner's gate unless a hold is active, in one transaction. Hold
// placement writes the hold and reads the gate, so exactly one of the two wins. The reads are not
// fenced: a hold must be visible while the owner's account is being deleted. The gate's life counts
// from now, so a slow acquire only shortens it.
func (s *Store) AcquireEraseGate(ctx context.Context, uid, token string, now time.Time) (held bool, err error) {
	gate, err := Doc(eraseGateCollection, uid)
	if err != nil {
		return false, err
	}
	now = now.UTC()
	err = s.client.RunTransaction(ctx, func(_ context.Context, raw *firestore.Transaction) error {
		tx := &Tx{store: s, tx: raw, owner: uid}
		var hold, current map[string]any
		if _, err = tx.Get(Ref{"legal_holds/" + uid}, &hold); err != nil {
			return err
		}
		if _, err = tx.Get(gate, &current); err != nil {
			return err
		}
		if held, err = activeHold(hold); err != nil || held {
			return err
		}
		expires, valid := current["expires_at"].(time.Time)
		if valid && current["token"] != token && current["state"] == "running" && now.Before(expires) && expires.Sub(now) <= maxEraseGateLife {
			return ErrEraseGateBusy
		}
		return tx.Set(gate, map[string]any{"schema_version": eraseGateSchema, "uid": uid, "kind": eraseGateKind, "token": token,
			"state": "running", "started_at": now, "finished_at": nil, "expires_at": now.Add(EraseGateLife)})
	})
	if errors.Is(err, ErrEraseGateBusy) || errors.Is(err, errHoldAuthority) {
		return false, err
	}
	return held, classify(err)
}

// ReleaseEraseGate removes the gate if token still owns it.
func (s *Store) ReleaseEraseGate(ctx context.Context, uid, token string) error {
	gate, err := Doc(eraseGateCollection, uid)
	if err != nil {
		return err
	}
	return classify(s.client.RunTransaction(ctx, func(_ context.Context, raw *firestore.Transaction) error {
		tx := &Tx{store: s, tx: raw, owner: uid}
		var current map[string]any
		if exists, err := tx.Get(gate, &current); err != nil || !exists || current["token"] != token {
			return err
		}
		return tx.Delete(gate)
	}))
}

// activeHold answers only for a well-formed hold. Anything else must stop the erase.
func activeHold(hold map[string]any) (bool, error) {
	if (DeletionState{Hold: hold}).HoldClear() {
		return false, nil
	}
	released := map[string]any{"active": false, "schema_version": hold["schema_version"], "issuer": hold["issuer"]}
	if hold["active"] == true && (DeletionState{Hold: released}).HoldClear() {
		return true, nil
	}
	return false, errHoldAuthority
}
