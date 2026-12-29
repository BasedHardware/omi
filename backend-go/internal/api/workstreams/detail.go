package workstreams

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Detail is the canonical workstream and the related records visible to the caller.
type Detail struct {
	Workstream  Workstream       `json:"workstream"`
	Events      []Event          `json:"recent_events"`
	Tasks       []map[string]any `json:"tasks"`
	Artifacts   []Artifact       `json:"artifacts"`
	Checkpoints []Checkpoint     `json:"checkpoints"`
}

// DetailUnit reads the projection in one account-fenced snapshot.
func DetailUnit(read func(context.Context, apix.Call, string) (Detail, error)) apix.Unit {
	policy := readPolicy()
	policy.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	policy.DataDomain = apix.DomainActionItems
	route := apix.Route{Method: "GET", Pattern: "/v1/workstreams/{workstream_id}", Policy: policy, Handle: apix.Typed(
		func(in apix.Input) (string, *apix.Error) { return workflowID(in, "workstream_id") },
		func(ctx context.Context, c apix.Call, id string) (Detail, error) {
			d, err := read(ctx, c, id)
			return d, workflowError(err)
		}, jsonResponse[Detail])}
	return apix.Unit{Name: "workstream-detail", Routes: []apix.Route{route}, Reasons: []apix.Reason{reasonWorkflowMissing, reasonBlankID}}
}
