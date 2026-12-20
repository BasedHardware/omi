// Package appstail owns the remaining non-generation apps endpoints.
package appstail

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

type data = map[string]any

// Change compares Before in the transaction. A nil Before creates, a nil Fields deletes.
type Change struct {
	ID, Owner      string
	Before, Fields data
	Catalog        bool
}

// Documents operates on plugins_data and its API keys.
type Documents interface {
	App(context.Context, apix.Call, string) (data, error)
	Find(context.Context, apix.Call, data) ([]data, error)
	Apply(context.Context, apix.Call, Change) error
	Keys(context.Context, apix.Call, string) ([]data, error)
	TenantDoc(context.Context, apix.Call, ...string) (data, error)
}

// Access stores tester memberships and the shared summary set.
type Access interface {
	Tester(context.Context, apix.Call, string, data) error
	Available(context.Context, apix.Call, data) (bool, error)
	Enabled(context.Context, apix.Call, string) (bool, error)
	Enable(context.Context, apix.Call, string, string) error
	Summary(context.Context, apix.Call, string, string) ([]string, bool, error)
	// Username reports false, writing nothing, when another account holds the name.
	Username(context.Context, apix.Call, string) (bool, error)
}

// Grants holds expiring, single-use authorizations.
type Grants interface {
	State(context.Context, apix.Call, string, string) error
	Consume(context.Context, apix.Call, string) (string, string, error)
	Claim(context.Context, apix.Call, string, time.Duration) (bool, error)
}

// Store is implemented by appstailstore.
type Store interface {
	Documents
	Access
	Grants
}

// Identity verifies anonymous source credentials and current Firebase providers.
type Identity interface {
	Account(context.Context, apix.Call) (data, error)
	Anonymous(context.Context, apix.Call, string, string) bool
	Federated(context.Context, apix.Call) (bool, error)
	Migrated(context.Context, apix.Call, string) error
}

// Media owns GCS uploads and window-exact signed playback manifests.
type Media interface {
	Thumbnail(context.Context, apix.Call, string, []byte) (string, error)
	Audio(context.Context, apix.Call, string, data) (data, error)
}

// Grant is issued only by the scoped plugin transport verifier.
type Grant struct {
	UID, Nonce, Binding string
	Expires             time.Time
}

// Plugins verifies app, capability, purpose and conversation before admission.
type Plugins interface {
	Verify(string, string, string, string, time.Time) (Grant, *apix.Error)
	Matches(string, string, data) bool
	Connection(context.Context, apix.Call) (string, error)
}

// Social isolates Twitter profile, tweet verification and memory creation.
type Social interface {
	Profile(context.Context, apix.Call, string) (data, error)
	Tweet(context.Context, apix.Call, string, string) (string, bool, error)
	Memories(context.Context, apix.Call, string, string) error
}

// Prompts checks generated-compute entitlement before generating a persona prompt.
type Prompts interface {
	Persona(context.Context, apix.Call, string, string) (string, error)
}

// Provider holds discovered MCP metadata.
type Provider struct {
	Authorization, Registration, Token, Logo string
	Scopes                                   []string
}

// MCP isolates outbound metadata, registration, token and tool requests.
type MCP interface {
	Discover(context.Context, apix.Call, string) (Provider, error)
	Register(context.Context, apix.Call, Provider, string) (string, string, error)
	Authorize(context.Context, apix.Call, Provider, string, string, string) (string, string, error)
	Exchange(context.Context, apix.Call, data, string) (data, error)
	Refresh(context.Context, apix.Call, data) (data, error)
	Tools(context.Context, apix.Call, string, string) ([]data, error)
}

// Ports is supplied at composition. No external client is wired by this unit.
type Ports struct {
	Store    Store
	Clock    clock.Clock
	NewID    func() string
	Identity Identity
	Media    Media
	Social   Social
	Prompts  Prompts
	Plugins  Plugins
	MCP      MCP
	BaseURL  string
	Notify   func(context.Context, apix.Call, string, string, string) error
}
