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
