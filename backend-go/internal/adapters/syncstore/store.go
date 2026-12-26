// Package syncstore implements tenant metadata operations inside an existing
// deletion-fenced transaction. The caller owns transaction lifetime and retry.
package syncstore

import (
	"errors"
	"strings"
)

// Transaction is the subset of docstore.Tx needed by the sync ledger.
type Transaction[R any] interface {
	Get(R, any) (bool, error)
	Set(R, any) error
	Update(R, map[string]any) error
}

// Store builds references exclusively below the authenticated owner.
type Store[R any, T Transaction[R]] struct {
	doc func(string, string, ...string) (R, error)
}

// New binds docstore.Doc and the transaction type used by the composition root.
func New[T Transaction[R], R any](doc func(string, string, ...string) (R, error)) Store[R, T] {
	return Store[R, T]{doc}
}

// Load reads a job or conversation from the deletion snapshot.
func (s Store[R, T]) Load(tx T, owner, collection, id string, dst any) (bool, error) {
	if collection != "sync_http_jobs" && collection != "conversations" {
		return false, errors.New("unknown sync collection")
	}
	ref, err := s.doc("users", owner, collection, id)
	if err != nil {
		return false, err
	}
	return tx.Get(ref, dst)
}

// Claim compares the lease before replacing the staging or accepted receipt.
func (s Store[R, T]) Claim(tx T, owner, id, expected string, row map[string]any) (bool, error) {
	ref, err := s.doc("users", owner, "sync_http_jobs", id)
	if err != nil {
		return false, err
	}
	token, ok := row["token"].(string)
	if !ok || strings.TrimSpace(token) == "" || token == expected {
		return false, errors.New("invalid sync lease")
	}
	var prior struct {
		Token string `firestore:"token"`
	}
	exists, err := tx.Get(ref, &prior)
	if err == nil && prior.Token == token {
		return true, nil // The claim's commit landed and its reply was lost.
	}
	if err != nil || exists != (expected != "") || prior.Token != expected {
		return false, err
	}
	return true, tx.Set(ref, row)
}

// End only lowers pending counts on repeats of the same end decision.
func (s Store[R, T]) End(tx T, owner, id string, marker map[string]any) (bool, error) {
	ref, err := s.doc("users", owner, "recording_sessions", id)
	if err != nil {
		return false, err
	}
	var session struct {
		UID string         `firestore:"uid"`
		End map[string]any `firestore:"capture_end"`
	}
	ok, err := tx.Get(ref, &session)
	if err != nil || !ok || session.UID != owner {
		return false, err
	}
	next := newer(session.End, marker)
	if next == nil {
		return true, nil
	}
	return true, tx.Update(ref, map[string]any{"capture_end": next})
}

func newer(old, marker map[string]any) map[string]any {
	before, exists := old["end_decided_at"].(float64)
	after, ok := marker["end_decided_at"].(float64)
	if !ok {
		return nil
	}
	if !exists || after > before {
		return marker
	}
	pending, valid := marker["pending_wals"].(int64)
	previous, known := old["pending_wals"].(int64)
	if valid && known && after == before && pending < previous {
		old["pending_wals"] = pending
		return old
	}
	return nil
}
