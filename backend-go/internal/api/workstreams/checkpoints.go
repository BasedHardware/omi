package workstreams

import (
	"bytes"
	"context"
	"encoding/json"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Mutation identifies a workflow write and its owning account generation.
type Mutation struct {
	WorkstreamID string
	Key          string
	Generation   int64
}

// CheckpointProposal is the context and journal position reported by one runtime.
type CheckpointProposal struct {
	RuntimeID string        `json:"runtime_id" firestore:"runtime_id"`
	Sequence  int64         `json:"last_event_sequence" firestore:"last_event_sequence"`
	Context   string        `json:"context_summary" firestore:"context_summary"`
	Evidence  []EvidenceRef `json:"evidence_refs" firestore:"evidence_refs"`
}

// Checkpoint is the most recent saved context for one runtime.
type Checkpoint struct {
	CheckpointProposal
	ID           string    `json:"checkpoint_id" firestore:"checkpoint_id"`
	WorkstreamID string    `json:"workstream_id" firestore:"workstream_id"`
	UpdatedAt    time.Time `json:"updated_at" firestore:"updated_at"`
}

// CheckpointWrite is an idempotent checkpoint upsert.
type CheckpointWrite struct {
	Mutation
	CheckpointProposal
}

// CheckpointStore persists and lists owner-scoped checkpoints.
type CheckpointStore interface {
	UpsertCheckpoint(context.Context, apix.Call, CheckpointWrite) (Checkpoint, error)
	ListCheckpoints(context.Context, apix.Call, string) ([]Checkpoint, error)
}

func checkpointRoutes(store CheckpointStore) []apix.Route {
	const path = "/v1/workstreams/{workstream_id}/checkpoints"
	read := focusPolicy(apix.BodyNone)
	read.DataDomain = apix.DomainActionItems
	write := workflowWritePolicy()
	return []apix.Route{
		{Method: "PUT", Pattern: path + "/{runtime_id}", Policy: write, Handle: apix.Typed(decodeCheckpoint,
			func(ctx context.Context, call apix.Call, in CheckpointWrite) (Checkpoint, error) {
				result, err := store.UpsertCheckpoint(ctx, call, in)
				return result, workflowError(err)
			}, jsonResponse[Checkpoint])},
		{Method: "GET", Pattern: path, Policy: read, Handle: apix.Typed(
			func(in apix.Input) (string, *apix.Error) { return workflowID(in, "workstream_id") },
			store.ListCheckpoints, jsonResponse[[]Checkpoint])},
	}
}

func workflowWritePolicy() apix.Policy {
	p := focusPolicy(128 << 10)
	p.DataDomain = apix.DomainActionItems
	p.Headers = []string{"Idempotency-Key", "X-Account-Generation"}
	return p
}

func decodeMutation(in apix.Input) (Mutation, *apix.Error) {
	id, refused := workflowID(in, "workstream_id")
	if refused != nil {
		return Mutation{}, refused
	}
	key := in.Header("Idempotency-Key")
	if key == "" || utf8.RuneCountInString(key) > 256 {
		return Mutation{}, workflowIssue("header", "Idempotency-Key", key)
	}
	raw := in.Header("X-Account-Generation")
	generation, err := strconv.ParseInt(strings.TrimSpace(raw), 10, 64)
	if err != nil || generation < 0 {
		return Mutation{}, workflowIssue("header", "X-Account-Generation", raw)
	}
	return Mutation{WorkstreamID: id, Key: key, Generation: generation}, nil
}

func decodeCheckpoint(in apix.Input) (CheckpointWrite, *apix.Error) {
	mutation, refused := decodeMutation(in)
	if refused != nil {
		return CheckpointWrite{}, refused
	}
	runtime, refused := workflowID(in, "runtime_id")
	if refused != nil {
		return CheckpointWrite{}, refused
	}
	wire := struct {
		RuntimeID string        `json:"runtime_id"`
		Context   *string       `json:"context_summary"`
		Sequence  *int64        `json:"last_event_sequence"`
		Evidence  []EvidenceRef `json:"evidence_refs"`
	}{Evidence: []EvidenceRef{}}
	decoder := json.NewDecoder(bytes.NewReader(in.Body))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&wire); err != nil || !json.Valid(in.Body) {
		return CheckpointWrite{}, apix.BadJSON(0)
	}
	if wire.Sequence == nil || wire.Context == nil {
		return CheckpointWrite{}, workflowIssue("body", "checkpoint", nil)
	}
	proposal := CheckpointProposal{RuntimeID: wire.RuntimeID, Sequence: *wire.Sequence, Context: *wire.Context, Evidence: wire.Evidence}
	if !proposal.valid() {
		return CheckpointWrite{}, workflowIssue("body", "checkpoint", nil)
	}
	if runtime != proposal.RuntimeID {
		return CheckpointWrite{}, &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: "runtime_id path and body must match"}
	}
	return CheckpointWrite{Mutation: mutation, CheckpointProposal: proposal}, nil
}

func (p CheckpointProposal) valid() bool {
	if !stableID(p.RuntimeID) || p.Sequence < 0 || utf8.RuneCountInString(p.Context) > 4000 || p.Evidence == nil || len(p.Evidence) > 50 {
		return false
	}
	for _, e := range p.Evidence {
		if !e.valid() {
			return false
		}
	}
	return true
}

// Valid reports whether a stored checkpoint can be returned to the caller.
func (c Checkpoint) Valid() bool {
	return stableID(c.ID) && stableID(c.WorkstreamID) && !c.UpdatedAt.IsZero() && c.valid()
}
