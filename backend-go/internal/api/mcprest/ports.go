// Package mcprest stages the MCP API-key REST reads.
package mcprest

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Document is a stored or prepared row.
type Document = map[string]any

// KeyRef is authenticated key metadata. Hash is the lookup digest, never the bearer secret.
type KeyRef struct {
	ID, App, Hash string
	Fresh, Fill   bool
}

// Goals supplies the full normalized goal documents from a single fenced read.
type Goals interface {
	StoredList(ctx context.Context, call apix.Call, includeInactive bool) ([]Document, error)
}

// ListQuery requests a product-ordered list, with a lookahead included in Limit.
type ListQuery struct {
	Completed        *bool
	DueStart, DueEnd *time.Time
	Limit, Offset    int
}

// ActionItems supplies the product list and the bounded sync feed.
type ActionItems interface {
	List(ctx context.Context, call apix.Call, q ListQuery) ([]Document, error)
	SyncPage(ctx context.Context, call apix.Call, since time.Time, after *Keyset, limit int) ([]Document, *Keyset, error)
}

// KeyUse records use of a fresh key after admission.
type KeyUse interface {
	Touch(ctx context.Context, call apix.Call, key KeyRef) error
}

// Limits spends a slot after the staging scope check.
type Limits interface {
	Take(ctx context.Context, call apix.Call, limit apix.RateLimit, key string) (apix.Count, error)
}

// Deps provides the stores and the staging bindings for the pending apix hooks.
type Deps struct {
	Goals       Goals
	ActionItems ActionItems
	KeyUse      KeyUse
	Key         func(context.Context, apix.Call) (KeyRef, bool)
	Limits      Limits
}

var (
	// ErrIndexBuilding marks a missing action-item query index.
	ErrIndexBuilding = errors.New("mcp: action-item index is building")
	// ErrKeyRevoked means the key disappeared or was revoked during touch.
	ErrKeyRevoked = errors.New("mcp: key revoked during touch")
	// ErrAuthUnavailable means the marker could not be read during touch.
	ErrAuthUnavailable = errors.New("mcp: revocation state unknown during touch")
)
