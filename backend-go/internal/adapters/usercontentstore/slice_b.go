package usercontentstore

import (
	"context"
	"net"
	"net/netip"
	"sync"

	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
)

// RecapShareIndex deletes a recap lookup only when the stored owner matches.
// It runs after the authoritative Firestore delete has committed.
type RecapShareIndex interface {
	RemoveIfOwner(ctx context.Context, owner, summaryID string) error
}

// WebhookResolver allows config-time validation to use the system resolver in
// service and deterministic DNS answers in staging.
type WebhookResolver interface {
	LookupNetIP(ctx context.Context, network, host string) ([]netip.Addr, error)
}

// ButtonDelivery connects to the shared devwebhook transport. It owns delivery
// safety, retries, health and DLQ. EventID is the outbound idempotency key.
type ButtonDelivery interface {
	DeliverButton(ctx context.Context, owner, target string, event usercontent.ButtonEvent) error
}

// ProfileCache configures Python's versioned user_ai_profile Redis projection.
// InvalidationError observes a failed invalidation without identifiers or error text.
type ProfileCache struct {
	Enabled           bool
	GlobalVersion     string
	InvalidationError func()
}

// SliceBConfig supplies the staging dependencies that are independent of Slice A.
type SliceBConfig struct {
	ShareIndex   RecapShareIndex
	ProfileCache ProfileCache
	Resolver     WebhookResolver
	Delivery     ButtonDelivery
}

// SliceBStore implements the staged B1a and B2 routes. It can be shared across requests.
type SliceBStore struct {
	store *Store
	cfg   SliceBConfig

	buttonMu sync.Mutex
	buttons  map[buttonKey]*buttonLock
}

// NewSliceB constructs the staging adapter without opening connections.
// The share index and delivery can be injected after their integration gates close.
func NewSliceB(store *Store, cfg SliceBConfig) *SliceBStore {
	if cfg.Resolver == nil {
		cfg.Resolver = &net.Resolver{}
	}
	if cfg.ProfileCache.GlobalVersion == "" {
		cfg.ProfileCache.GlobalVersion = "1"
	}
	return &SliceBStore{store: store, cfg: cfg, buttons: make(map[buttonKey]*buttonLock)}
}
