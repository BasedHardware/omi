package adminopstailstore

import (
	"context"
	"errors"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// PromptsTTL matches Python's per-process serving_config cache for desktop_prompts
// (FSR_SERVING_CONFIG_TTL_SECONDS=60 in prod, lever serving_config_cache at 100).
const PromptsTTL = 60 * time.Second

// Prompts serves the active desktop_prompts query from a per-process cache.
// The documents are admin-authored configuration, identical for every caller.
type Prompts struct {
	store Store
	clock clock.Clock

	mu      sync.Mutex
	until   time.Time
	cached  []map[string]any
	fetched bool
}

// NewPrompts builds the prompts port from apid's shared Firestore client.
func NewPrompts(docs *docstore.Store, c clock.Clock) (*Prompts, error) {
	if docs == nil || c == nil {
		return nil, errors.New("adminopstailstore: prompts needs docs and clock")
	}
	return &Prompts{store: Store{DB: docs}, clock: c}, nil
}

// Prompts returns the cached rows. Callers must not modify them. A failed
// query is never cached and never answered with an expired entry, as in Python.
func (p *Prompts) Prompts(ctx context.Context, c apix.Call) ([]map[string]any, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	now := p.clock.Now()
	if p.fetched && now.Before(p.until) {
		return p.cached, c.Err()
	}
	rows, err := p.store.Prompts(ctx, c)
	if err != nil {
		return nil, err
	}
	p.cached, p.until, p.fetched = rows, now.Add(PromptsTTL), true
	return rows, nil
}
