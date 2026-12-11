// Package mcpkeys authenticates MCP API keys and records admitted fresh-key use.
package mcpkeys

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// GlobalKeys is the pending docstore capability for mcp_api_keys.
type GlobalKeys interface {
	FindByHash(ctx context.Context, hash string) (id string, fields map[string]any, found bool, err error)
	Transaction(ctx context.Context, fn func(KeyTx) error) error
}

// KeyTx allows reading a key and updating only the last-used timestamp.
type KeyTx interface {
	Get(id string) (map[string]any, bool, error)
	UpdateLastUsed(id string, at time.Time) error
}

// Grants reads the memory grant document in one fenced snapshot.
type Grants interface {
	MemoryGrants(ctx context.Context, call apix.Call) (map[string]any, error)
}

// Redis is the command surface used for revocation reads and atomic cache fills.
type Redis interface {
	Do(ctx context.Context, args ...string) (redisx.Value, error)
}

// Config binds the key and grant stores, cache, and clock.
type Config struct {
	Docs   GlobalKeys
	Grants Grants
	Redis  Redis
	Clock  clock.Clock
}

// Authenticator reads and touches MCP key authority.
type Authenticator struct {
	cfg Config
}

// New builds the authenticator and the admitted key-use adapter.
func New(cfg Config) *Authenticator {
	return &Authenticator{cfg: cfg}
}

// Identity is the staging form of apix.Principal with the pending KeyRef field.
type Identity struct {
	Principal apix.Principal
	Key       mcprest.KeyRef
}

// FencedGrants is the Firestore adapter for the already supported tenant grant read.
type FencedGrants struct {
	Docs *docstore.Store
}

// MemoryGrants reads the tenant's grant document without a write.
func (g FencedGrants) MemoryGrants(ctx context.Context, call apix.Call) (map[string]any, error) {
	owner := call.Tenant()
	ref, err := docstore.Doc("users", owner, "memory_control", "app_key_memory_grants")
	if err != nil {
		return nil, err
	}
	var fields map[string]any
	err = g.Docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		_, readErr := tx.Get(ref, &fields)
		return readErr
	})
	return fields, err
}
