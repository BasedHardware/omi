package workstreams

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// PendingStore reconciles the attention ledger before collecting outstanding jobs.
type PendingStore interface {
	Pending(context.Context, apix.Call) (PendingSnapshot, error)
}

// PendingSnapshot excludes unset optional item fields like the Python response model.
type PendingSnapshot struct {
	Enabled bool          `json:"enabled"`
	Today   bool          `json:"home_processing_today"`
	Items   []PendingItem `json:"items"`
	Unseen  int           `json:"attention_unseen_count"`
}

// PendingItem represents a stored capture or sync job.
type PendingItem struct {
	ID            string     `json:"id"`
	Kind          string     `json:"kind"`
	State         string     `json:"state"`
	Conversations []string   `json:"conversation_ids"`
	Step          string     `json:"home_step,omitempty"`
	Count         int        `json:"recording_count,omitempty"`
	Started       *string    `json:"started_at"`
	Duration      apix.Float `json:"duration_seconds"`
	Updated       *string    `json:"updated_at"`
}

// PendingUnit requires write wiring because the GET resolves stale attention rows.
func PendingUnit(store PendingStore) apix.Unit {
	policy := focusPolicy(apix.BodyNone)
	policy.DataDomain = apix.DomainConversations
	policy.AuthActivity = apix.AuthWithActivityHooks
	return apix.Unit{Name: "pending-work", Reasons: []apix.Reason{"pending_unavailable"}, Routes: []apix.Route{{Method: "GET", Pattern: "/v1/pending-work", Policy: policy, Handle: func(ctx context.Context, c apix.Call, _ apix.Input) (apix.Output, error) {
		result, err := store.Pending(ctx, c)
		return apix.Output{Body: result}, err
	}}}}
}
