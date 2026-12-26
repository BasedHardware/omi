package edge

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Ports is everything the unit needs from outside. The binary fills it in; the unit does
// no I/O of its own. Every method that leaves the process takes the request's apix.Call.
type Ports struct {
	Flags    FlagStore
	Trends   TrendStore
	MapCache MapCache
	Maps     MapRenderer
	Metrics  Exposition
	Clock    clock.Clock
	Config   Config
}

// Config is the unit's typed configuration, read once by the mount file.
type Config struct {
	// MetricsSecret is the bearer token GET /metrics requires. Empty refuses every request.
	MetricsSecret string
	// HoldIOSMinBuild is the lowest iOS build that may be told the upload hold is on.
	HoldIOSMinBuild string
	// FlagsMaxAge is how long a flags snapshot may go unconfirmed by the store and still be
	// served.
	FlagsMaxAge time.Duration
}

// DefaultFlagsMaxAge is ten missed store polls.
const DefaultFlagsMaxAge = 10 * time.Minute

// FlagStore returns the process's snapshot of the flag store, refreshing it when due. It
// never fails: a store that cannot be read leaves the held snapshot, with its age.
type FlagStore interface {
	Snapshot(ctx context.Context, call apix.Call) rules.FlagSnapshot
}

// TrendStore reads the trends collection, which belongs to no account.
type TrendStore interface {
	// Categories returns every trends document.
	Categories(ctx context.Context, call apix.Call) ([]rules.TrendCategory, error)
	// Topics returns the topics stored under one category, in stored order.
	Topics(ctx context.Context, call apix.Call, categoryID string) ([]rules.TrendTopic, error)
}

// LockState is the outcome of asking for a render lock. The set is closed.
type LockState uint8

// The lock states.
const (
	// LockAcquired means this request renders.
	LockAcquired LockState = iota + 1
	// LockHeld means another request is rendering the same map.
	LockHeld
	// LockUnavailable means the lock store could not be asked. Use the offline canvas.
	LockUnavailable
)

// LockStates lists every lock state.
func LockStates() []LockState { return []LockState{LockAcquired, LockHeld, LockUnavailable} }

// MapCache is the shared cache of rendered maps and its stampede lock. It is a cache, not
// a record: a failed read is a miss, and a failed write or release is dropped by the
// adapter, which counts it. Nothing here can fail a request.
type MapCache interface {
	Get(ctx context.Context, call apix.Call, key string) (image []byte, found bool)
	Put(ctx context.Context, call apix.Call, key string, image []byte)
	Lock(ctx context.Context, call apix.Call, key string) LockState
	Unlock(ctx context.Context, call apix.Call, key string)
}

// RenderRequest is one map to render: the pins, where the frame sits, and its size.
type RenderRequest struct {
	Pins   []rules.Pin
	Frame  rules.Frame
	Width  int
	Height int
	Theme  rules.Theme
}

// The ways a render fails. The adapter returns exactly one of them, wrapped.
var (
	// ErrMapKeyMissing means no provider key is configured.
	ErrMapKeyMissing = errors.New("edge: map provider key is not configured")
	// ErrMapProviderUnreachable means no complete answer arrived from the provider.
	ErrMapProviderUnreachable = errors.New("edge: map provider did not answer")
	// ErrMapProviderRejected means the provider answered with an error or not an image.
	ErrMapProviderRejected = errors.New("edge: map provider refused the render")
	// ErrMapProviderDegraded means the provider flagged the image as a degraded render.
	ErrMapProviderDegraded = errors.New("edge: map provider sent a degraded render")
	// ErrMapRenderInvalid means the image could not take its pins.
	ErrMapRenderInvalid = errors.New("edge: map render could not be finished")
)

// MapRenderer fetches a map from the provider and draws the pins on it. It is a paid call.
// It returns a finished PNG or one of the ErrMap errors, and never a partial image.
type MapRenderer interface {
	Render(ctx context.Context, call apix.Call, req RenderRequest) ([]byte, error)
}

// Exposition is the process's metrics in the Prometheus text format.
type Exposition interface {
	Expose(ctx context.Context, call apix.Call) (contentType string, body []byte, err error)
}
