// Package insights serves stored advice, Wrapped status, and knowledge graphs.
package insights

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// AdviceDraft holds the validated fields for a new advice item.
type AdviceDraft struct {
	Content         string
	Category        string
	Reasoning       *string
	SourceApp       *string
	Confidence      float64
	ContextSummary  *string
	CurrentActivity *string
}

// Advice is the released advice response.
type Advice struct {
	ID              string  `json:"id"`
	Content         string  `json:"content"`
	Category        string  `json:"category"`
	Reasoning       *string `json:"reasoning"`
	SourceApp       *string `json:"source_app"`
	Confidence      float64 `json:"confidence"`
	ContextSummary  *string `json:"context_summary"`
	CurrentActivity *string `json:"current_activity"`
	CreatedAt       string  `json:"created_at"`
	UpdatedAt       string  `json:"updated_at"`
	IsRead          bool    `json:"is_read"`
	IsDismissed     bool    `json:"is_dismissed"`
}

// AdviceQuery selects a slice of an owner’s advice feed.
type AdviceQuery struct {
	Limit, Offset    int
	Category         string
	IncludeDismissed bool
}

// AdvicePatch holds the supplied read and dismissal flags.
type AdvicePatch struct {
	ID          string
	IsRead      *bool
	IsDismissed *bool
}

// Status carries the legacy status message.
type Status struct {
	Status string `json:"status"`
}

// Wrapped reports the status of the saved annual recap.
type Wrapped struct {
	Status   string         `json:"status"`
	Year     int            `json:"year"`
	Result   map[string]any `json:"result"`
	Error    *string        `json:"error"`
	Progress map[string]any `json:"progress"`
}

// Graph is the cursorless graph view.
type Graph struct {
	Nodes     []map[string]any `json:"nodes"`
	Edges     []map[string]any `json:"edges"`
	Truncated bool             `json:"truncated"`
	NodeCount int              `json:"node_count"`
	EdgeCount int              `json:"edge_count"`
	NodeLimit int              `json:"node_limit"`
	EdgeLimit int              `json:"edge_limit"`
}

// GraphQuery selects one page of the canonical graph.
type GraphQuery struct {
	Limit  int
	Cursor *string
}

// GraphPage holds one revision-fenced page of the canonical graph.
type GraphPage struct {
	Nodes        []map[string]any `json:"nodes"`
	Edges        []map[string]any `json:"edges"`
	HasMore      bool             `json:"has_more"`
	NextCursor   *string          `json:"next_cursor"`
	CatalogNodes []map[string]any `json:"catalog_nodes"`
}

// Store supplies the three Insights data families.
type Store interface {
	adviceStore
	graphStore
	wrappedStore
}

type adviceStore interface {
	CreateAdvice(context.Context, apix.Call, AdviceDraft) (Advice, error)
	ListAdvice(context.Context, apix.Call, AdviceQuery) ([]Advice, error)
	PatchAdvice(context.Context, apix.Call, AdvicePatch) (Advice, error)
	DeleteAdvice(context.Context, apix.Call, string) (Status, error)
	MarkAdviceRead(context.Context, apix.Call, struct{}) (Status, error)
}

type wrappedStore interface {
	Wrapped(context.Context, apix.Call, int) (Wrapped, error)
}

type graphStore interface {
	Graph(context.Context, apix.Call, struct{}) (Graph, error)
	CanonicalGraph(context.Context, apix.Call, GraphQuery) (GraphPage, error)
	DeleteGraph(context.Context, apix.Call, struct{}) (Status, error)
}

// Insights response reasons.
const (
	Invalid     apix.Reason = "insights_invalid"
	Missing     apix.Reason = "insights_missing"
	Conflict    apix.Reason = "insights_conflict"
	Unavailable apix.Reason = "insights_unavailable"
)

// Refuse constructs an expected Insights response.
func Refuse(status int, reason apix.Reason, detail string) *apix.Error {
	return &apix.Error{Status: status, Reason: reason, Detail: detail}
}

// Unit declares the deterministic Insights routes.
func Unit(store Store) apix.Unit {
	const advice, graph = "/v1/advice", "/v1/knowledge-graph"
	item := advice + "/{advice_id}"
	wrapped := route(apix.EffectPureRead, "GET", "/v1/wrapped/{year}", apix.BodyNone, decodeYear, store.Wrapped)
	wrapped.Policy.DataDomain = apix.DomainUserProfile
	canonical := route(apix.EffectPureRead, "GET", graph+"/canonical", apix.BodyNone, decodeGraph, store.CanonicalGraph)
	canonical.Policy.RateLimit = apix.RateLimit{
		Name: "knowledge_graph:canonical", Subject: apix.SubjectUID, Max: 120, Window: time.Hour, Outage: apix.OutageAllow,
	}
	return apix.Unit{
		Name: "insights", Reasons: Reasons(),
		Routes: []apix.Route{
			route(apix.EffectMutation, "POST", advice, 1<<20, decodeDraft, store.CreateAdvice),
			route(apix.EffectPureRead, "GET", advice, apix.BodyNone, decodeAdviceQuery, store.ListAdvice),
			route(apix.EffectMutation, "PATCH", item, 1<<20, decodePatch, store.PatchAdvice),
			route(apix.EffectMutation, "DELETE", item, apix.BodyNone, decodeAdviceID, store.DeleteAdvice),
			route(apix.EffectMutation, "POST", advice+"/mark-all-read", apix.BodyNone, noInput, store.MarkAdviceRead),
			wrapped, canonical,
			route(apix.EffectPureRead, "GET", graph, apix.BodyNone, noInput, store.Graph),
			route(apix.EffectMutation, "DELETE", graph, apix.BodyNone, noInput, store.DeleteGraph),
		},
	}
}

func route[Req, Resp any](effect apix.Effect, method, path string, body int64, decode func(apix.Input) (Req, *apix.Error),
	serve func(context.Context, apix.Call, Req) (Resp, error),
) apix.Route {
	return apix.Route{
		Method: method, Pattern: path,
		Policy: apix.Policy{
			Effect: effect,
			Auth:   []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced,
			RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: body, JSONBody: body != apix.BodyNone,
			Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainMemories,
		},
		Handle: apix.Typed(decode, serve, func(value Resp) apix.Output { return apix.Output{Body: value} }),
	}
}

func noInput(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }

// Reasons returns the closed response labels.
func Reasons() []apix.Reason {
	return []apix.Reason{Invalid, Missing, Conflict, Unavailable}
}
