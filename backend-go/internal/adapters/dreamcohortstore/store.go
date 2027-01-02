// Package dreamcohortstore implements the Dream control read and owner metadata merge.
package dreamcohortstore

import (
	"context"
	"encoding/json"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Store shares Python's ten-second operator switch cache across callers.
type Store struct {
	docs    *docstore.Store
	clock   clock.Clock
	enabled bool
	mu      sync.Mutex
	until   time.Time
	allowed bool
}

// New binds one process's control cache to its Firestore database.
func New(docs *docstore.Store, c clock.Clock, enabled bool) *Store {
	return &Store{docs: docs, clock: c, enabled: enabled}
}

func (s *Store) active(ctx context.Context) bool {
	if !s.enabled {
		return false
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.clock.Now().Before(s.until) {
		return s.allowed
	}
	ref, err := docstore.Doc("dream_control", "global")
	if err != nil {
		return false
	}
	bounded, cancel := context.WithTimeout(ctx, 500*time.Millisecond)
	defer cancel()
	var row map[string]any
	_, err = s.docs.ReadGlobal(bounded, ref, &row)
	if err == nil {
		value, exists := row["enabled"]
		s.allowed = !exists || value == true
	}
	s.until = s.clock.Now().Add(10 * time.Second)
	return s.allowed
}

// Record replaces both fields, including an explicit null for an omitted build.
func (s *Store) Record(ctx context.Context, c apix.Call, channel string, number *json.Number) (bool, error) {
	if !s.active(ctx) {
		return false, nil
	}
	// Python accepts arbitrary positive integers until Firestore encodes the write.
	var build *int64
	if number != nil {
		value, err := number.Int64()
		if err != nil {
			return false, err
		}
		build = &value
	}
	owner := c.Tenant()
	ref, err := docstore.Doc("users", owner)
	if err != nil {
		return false, err
	}
	err = s.docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		return tx.Merge(ref, map[string]any{"dream_release_channel": channel, "dream_app_build": build})
	})
	return err == nil, err
}
