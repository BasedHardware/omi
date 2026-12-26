package workstreams

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// DetailReader reads the thread and its recent journal, artifacts and checkpoints.
type DetailReader interface {
	Workstream(context.Context, apix.Call, string) (Workstream, error)
	ListEvents(context.Context, apix.Call, EventPage) ([]Event, error)
	ListArtifacts(context.Context, apix.Call, ArtifactPage) ([]Artifact, error)
	ListCheckpoints(context.Context, apix.Call, string) ([]Checkpoint, error)
}

type detail struct {
	Workstream  Workstream       `json:"workstream"`
	Events      []Event          `json:"recent_events"`
	Tasks       []map[string]any `json:"tasks"`
	Artifacts   []Artifact       `json:"artifacts"`
	Checkpoints []Checkpoint     `json:"checkpoints"`
}

// DetailUnit uses the goal detail projection for linked action items.
func DetailUnit(store DetailReader, tasks func(context.Context, apix.Call, string) ([]map[string]any, error)) apix.Unit {
	policy := readPolicy()
	policy.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	policy.DataDomain = apix.DomainActionItems
	route := apix.Route{Method: "GET", Pattern: "/v1/workstreams/{workstream_id}", Policy: policy, Handle: apix.Typed(
		func(in apix.Input) (string, *apix.Error) { return workflowID(in, "workstream_id") },
		func(ctx context.Context, c apix.Call, id string) (detail, error) {
			var d detail
			var err error
			if d.Workstream, err = store.Workstream(ctx, c, id); err != nil {
				return d, workflowError(err)
			}
			if d.Tasks, err = tasks(ctx, c, id); err != nil {
				return d, workflowError(err)
			}
			page := EventPage{WorkstreamID: id, After: max(0, d.Workstream.Sequence-100), Limit: 100}
			if d.Events, err = store.ListEvents(ctx, c, page); err != nil {
				return d, workflowError(err)
			}
			if d.Artifacts, err = store.ListArtifacts(ctx, c, ArtifactPage{WorkstreamID: id, Limit: 100}); err != nil {
				return d, workflowError(err)
			}
			d.Checkpoints, err = store.ListCheckpoints(ctx, c, id)
			return d, workflowError(err)
		}, jsonResponse[detail])}
	return apix.Unit{Name: "workstream-detail", Routes: []apix.Route{route}, Reasons: []apix.Reason{reasonWorkflowMissing, reasonBlankID}}
}
