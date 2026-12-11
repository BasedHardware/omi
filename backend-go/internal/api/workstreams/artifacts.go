package workstreams

import (
	"bytes"
	"context"
	"encoding/json"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ArtifactProposal describes a new version of a logical artifact.
type ArtifactProposal struct {
	LogicalKey  string        `json:"logical_key" firestore:"logical_key"`
	Version     int64         `json:"version" firestore:"version"`
	Supersedes  *string       `json:"supersedes_artifact_id" firestore:"supersedes_artifact_id"`
	Kind        string        `json:"kind" firestore:"kind"`
	URI         string        `json:"uri" firestore:"uri"`
	ContentHash string        `json:"content_hash" firestore:"content_hash"`
	SourceRun   *string       `json:"source_run_id" firestore:"source_run_id"`
	EventIDs    []string      `json:"evidence_event_ids" firestore:"evidence_event_ids"`
	Evidence    []EvidenceRef `json:"evidence_refs" firestore:"evidence_refs"`
}

// Artifact is one immutable artifact version with a mutable review status.
type Artifact struct {
	ArtifactProposal
	ID           string    `json:"artifact_id" firestore:"artifact_id"`
	WorkstreamID string    `json:"workstream_id" firestore:"workstream_id"`
	Status       string    `json:"status" firestore:"status"`
	CreatedAt    time.Time `json:"created_at" firestore:"created_at"`
}

// ArtifactCreate describes an idempotent version creation.
type ArtifactCreate struct {
	Mutation
	ArtifactProposal
}

// ArtifactTransition describes an idempotent review status change.
type ArtifactTransition struct {
	Mutation
	ArtifactID string
	Status     string
}

// ArtifactPage identifies an artifact list and its row limit.
type ArtifactPage struct {
	WorkstreamID string
	Limit        int
}

// ArtifactStore serves the owner's artifact history and review lifecycle.
type ArtifactStore interface {
	CreateArtifact(context.Context, apix.Call, ArtifactCreate) (Artifact, error)
	TransitionArtifact(context.Context, apix.Call, ArtifactTransition) (Artifact, error)
	ListArtifacts(context.Context, apix.Call, ArtifactPage) ([]Artifact, error)
}

func artifactRoutes(store ArtifactStore) []apix.Route {
	const path = "/v1/workstreams/{workstream_id}/artifacts"
	read := focusPolicy(apix.BodyNone)
	read.DataDomain = apix.DomainActionItems
	return []apix.Route{
		{Method: "POST", Pattern: path, Policy: workflowWritePolicy(), Handle: apix.Typed(decodeArtifactCreate,
			func(ctx context.Context, call apix.Call, in ArtifactCreate) (Artifact, error) {
				result, err := store.CreateArtifact(ctx, call, in)
				return result, workflowError(err)
			}, jsonResponse[Artifact])},
		{Method: "PATCH", Pattern: path + "/{artifact_id}/status", Policy: workflowWritePolicy(), Handle: apix.Typed(decodeArtifactTransition,
			func(ctx context.Context, call apix.Call, in ArtifactTransition) (Artifact, error) {
				result, err := store.TransitionArtifact(ctx, call, in)
				return result, workflowError(err)
			}, jsonResponse[Artifact])},
		{Method: "GET", Pattern: path, Policy: read, Handle: apix.Typed(decodeArtifactPage, store.ListArtifacts, jsonResponse[[]Artifact])},
	}
}

func decodeArtifactCreate(in apix.Input) (ArtifactCreate, *apix.Error) {
	mutation, refused := decodeMutation(in)
	if refused != nil {
		return ArtifactCreate{}, refused
	}
	proposal := ArtifactProposal{EventIDs: []string{}, Evidence: []EvidenceRef{}}
	if err := decodeWorkflowJSON(in.Body, &proposal); err != nil {
		return ArtifactCreate{}, err
	}
	if !proposal.valid() {
		return ArtifactCreate{}, workflowIssue("body", "artifact", nil)
	}
	return ArtifactCreate{Mutation: mutation, ArtifactProposal: proposal}, nil
}

func decodeArtifactTransition(in apix.Input) (ArtifactTransition, *apix.Error) {
	mutation, refused := decodeMutation(in)
	if refused != nil {
		return ArtifactTransition{}, refused
	}
	id, refused := workflowID(in, "artifact_id")
	if refused != nil {
		return ArtifactTransition{}, refused
	}
	var wire struct {
		Status string `json:"status"`
	}
	if err := decodeWorkflowJSON(in.Body, &wire); err != nil {
		return ArtifactTransition{}, err
	}
	if !validArtifactStatus(wire.Status) {
		return ArtifactTransition{}, workflowIssue("body", "status", wire.Status)
	}
	return ArtifactTransition{Mutation: mutation, ArtifactID: id, Status: wire.Status}, nil
}

func decodeWorkflowJSON[T any](body []byte, to *T) *apix.Error {
	decoder := json.NewDecoder(bytes.NewReader(body))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(to); err != nil || !json.Valid(body) {
		return apix.BadJSON(0)
	}
	return nil
}

func decodeArtifactPage(in apix.Input) (ArtifactPage, *apix.Error) {
	id, refused := workflowID(in, "workstream_id")
	if refused != nil {
		return ArtifactPage{}, refused
	}
	page := ArtifactPage{WorkstreamID: id, Limit: 100}
	if values := in.Query("limit"); len(values) > 0 {
		raw := values[len(values)-1]
		limit, err := strconv.Atoi(strings.TrimSpace(raw))
		if err != nil || limit < 1 || limit > 500 {
			return ArtifactPage{}, workflowIssue("query", "limit", raw)
		}
		page.Limit = limit
	}
	return page, nil
}

func (p ArtifactProposal) valid() bool {
	return validLength(p.LogicalKey, 1, 256) && p.Version > 0 && validLength(p.Kind, 1, 64) &&
		validLength(p.URI, 1, 2048) && validLength(p.ContentHash, 16, 128) &&
		(p.Supersedes == nil || stableID(*p.Supersedes)) && (p.SourceRun == nil || stableID(*p.SourceRun)) &&
		p.EventIDs != nil && len(p.EventIDs) <= 100 &&
		!slices.ContainsFunc(p.EventIDs, func(id string) bool { return !stableID(id) }) &&
		p.Evidence != nil && len(p.Evidence) <= 50 &&
		!slices.ContainsFunc(p.Evidence, func(e EvidenceRef) bool { return !e.valid() })
}

func validLength(value string, minimum, maximum int) bool {
	length := utf8.RuneCountInString(value)
	return length >= minimum && length <= maximum
}

func validArtifactStatus(value string) bool {
	return slices.Contains([]string{"draft", "awaiting_review", "approved", "delivered", "superseded"}, value)
}

// Valid reports whether a stored artifact can be returned by the API.
func (a Artifact) Valid() bool {
	return a.valid() && stableID(a.ID) && stableID(a.WorkstreamID) && validArtifactStatus(a.Status) && !a.CreatedAt.IsZero()
}
