package workstreams

import (
	"context"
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
	read := readPolicy()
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
	mutation, err := mutationHeaders(in)
	mutation.WorkstreamID = id
	return mutation, err
}

func mutationHeaders(in apix.Input) (Mutation, *apix.Error) {
	var issues []apix.Issue
	key := in.Header("Idempotency-Key")
	switch {
	case len(in.HeaderValues("Idempotency-Key")) == 0:
		issues = append(issues, invalidHeader("missing", "Idempotency-Key", nil))
	case key == "":
		issues = append(issues, invalidHeader("string_too_short", "Idempotency-Key", key))
	case utf8.RuneCountInString(key) > 256:
		issues = append(issues, invalidHeader("string_too_long", "Idempotency-Key", key))
	}
	raw := generationText(in.Header("X-Account-Generation"))
	// Use the selected header value while sharing the scalar integer parser.
	generation, parseIssues := apix.QueryInt(apix.Input{Query: func(name string) []string {
		if len(in.HeaderValues(name)) == 0 {
			return nil
		}
		return []string{raw}
	}}, "X-Account-Generation")
	for _, issue := range parseIssues {
		issue.Loc[0] = "header"
		issues = append(issues, issue)
	}
	if generation < 0 {
		issues = append(issues, invalidHeader("greater_than_equal", "X-Account-Generation", raw))
	}
	if len(issues) > 0 {
		return Mutation{}, apix.Invalid(issues...)
	}
	return Mutation{Key: key, Generation: int64(generation)}, nil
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
	d, refused := requestBody(in.Body)
	if refused != nil {
		return CheckpointWrite{}, refused
	}
	proposal := CheckpointProposal{
		RuntimeID: d.requiredText("runtime_id", 1, 128), Sequence: d.integer("last_event_sequence", 0),
		Context: d.requiredText("context_summary", 0, 4000), Evidence: d.evidence(),
	}
	if proposal.RuntimeID != "" && !stableID(proposal.RuntimeID) {
		d.add("runtime_id", "string_pattern_mismatch", "Input must be a stable ID")
	}
	d.extras("runtime_id", "last_event_sequence", "context_summary", "evidence_refs")
	if err := d.finish(); err != nil {
		return CheckpointWrite{}, err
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

// Starlette decodes raw HTTP header bytes as Latin-1.
func generationText(raw string) string {
	var b strings.Builder
	for i := range len(raw) {
		b.WriteRune(rune(raw[i]))
	}
	return b.String()
}
