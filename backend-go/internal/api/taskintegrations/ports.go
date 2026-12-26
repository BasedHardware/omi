package taskintegrations

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// StatusReads backs the two integration status GETs.
type StatusReads interface {
	Status(context.Context, apix.Call) (Status, error)
	Default(context.Context, apix.Call) (Default, error)
}

// PureRead exposes only reads. No route in this unit populates a cache.
type PureRead interface {
	StatusReads
	Debug(context.Context, apix.Call, DebugRequest) (Document, error)
}

// Store extends the read capability with the five receipt mutations.
type Store interface {
	PureRead
	Intervene(context.Context, apix.Call, Mutation) (Document, error)
	Feedback(context.Context, apix.Call, Mutation) (Document, error)
	Outcome(context.Context, apix.Call, Mutation) (Document, error)
	Snapshot(context.Context, apix.Call, SnapshotRequest) (Document, error)
}

// AppKey is open-ended because clients may select an unlinked integration.
type AppKey string

// Domain refusals use the Python routes' public error categories.
var (
	ErrLinkGeneration  = errors.New("feedback generation changed before linking")
	ErrGeneration      = errors.New("task intelligence generation mismatch")
	ErrConflict        = errors.New("task intelligence idempotency conflict")
	ErrStale           = errors.New("stale task snapshot")
	ErrInvalidWindow   = errors.New("invalid task snapshot or intervention window")
	ErrIntervention    = errors.New("task intervention not found")
	ErrChain           = errors.New("task attribution chain not found")
	ErrEvaluation      = errors.New("task evaluation not found")
	ErrHidden          = errors.New("task evaluation is not visible")
	ErrDeviceMissing   = errors.New("task device binding required")
	ErrDeviceMismatch  = errors.New("task device binding mismatch")
	ErrMalformed       = errors.New("invalid stored task intelligence record")
	ErrPeerUnavailable = errors.New("task intelligence peer port unavailable")
)

// IdempotencyKey identifies one logical submission within a tenant and generation.
type IdempotencyKey string

// Mutation contains a validated Python-shaped request and its generation and replay key.
type Mutation struct {
	Generation int64
	Key        IdempotencyKey
	Body       Document
	Now        time.Time
}

// Connection contains the entire permitted provider projection for the status API.
// The ids say where tasks go; null means nothing is chosen.
type Connection struct {
	AppKey        AppKey  `json:"app_key"`
	Connected     bool    `json:"connected"`
	WorkspaceGID  *string `json:"workspace_gid"`
	ProjectGID    *string `json:"project_gid"`
	TeamID        *string `json:"team_id"`
	SpaceID       *string `json:"space_id"`
	ListID        *string `json:"list_id"`
	DefaultListID *string `json:"default_list_id"`
}

// Default is the selected app, even when it has no provider document.
type Default struct {
	App *AppKey `json:"default_app"`
}

// Status returns the projected provider states and current selection.
type Status struct {
	Connections map[AppKey]Connection `json:"integrations"`
	Default
}

// DebugRequest carries the scope established by the shell and the device resolver.
type DebugRequest struct {
	EvaluationID, Device string
	Enabled              bool
	BindingError         error
	Now                  time.Time
}

// SnapshotRequest holds a validated body with its device binding applied, or a binding
// error to report after checking generation.
type SnapshotRequest struct {
	Mutation
	Kind         Contract
	BindingError error
}
