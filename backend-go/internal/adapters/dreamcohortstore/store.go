// Package dreamcohortstore implements the Dream control read and owner metadata merge.
package dreamcohortstore

import (
	"context"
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

func (s *Store) active(ctx context.Context, c apix.Call) bool {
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
	err = s.docs.FencedRead(bounded, c, c.Tenant(), func(tx *docstore.Tx) error {
		_, readErr := tx.Get(ref, &row)
		return readErr
	})
	if err == nil {
		value, exists := row["enabled"]
		s.allowed = !exists || value == true
	}
	s.until = s.clock.Now().Add(10 * time.Second)
	return s.allowed
}

// Record replaces both fields, including an explicit null for an omitted build.
func (s *Store) Record(ctx context.Context, c apix.Call, channel string, build *int64) (bool, error) {
	if !s.active(ctx, c) {
		return false, nil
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
