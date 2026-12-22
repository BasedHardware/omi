// Package reviewworktail declares the unmounted remainder of the review and task APIs.
package reviewworktail

import (
	"context"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Document carries a validated JSON object or an owner-scoped projection.
type Document = map[string]any

// Operation identifies a route after decoding its parameters.
type Operation int

// Operations supported by the store.
const (
	Items Operation = iota
	Answer
	ItemsV2
	AnswerV2
	Loop
	Undo
	Redo
	Page
	Correct
	Entities
	Stage
	Clear
	Delete
	Scores
	Promote
	PromoteID
	Create
	Drain
	Prepare
	Accept
	Pending
	RetryAll
	Retry
	Intent
	Detail
	Import
)

// Request carries no tenant identity. Only the shell's call authorizes access.
type Request struct {
	Op           Operation
	ID, Day, Key string
	Generation   int64
	Limit        int
	Body         Document
	IncludeTasks bool
}

// Store separates each domain's operations from HTTP decoding.
type Store interface {
	Review(context.Context, apix.Call, Request) (Document, error)
	Staged(context.Context, apix.Call, Request) (Document, error)
	Candidate(context.Context, apix.Call, Request) (Document, error)
	Processing(context.Context, apix.Call, Request) (Document, error)
	Workflow(context.Context, apix.Call, Request) (Document, error)
}

// Config exposes default-off product gates.
type Config struct{ Review, OpenLoops, Candidates bool }
type endpoint func(context.Context, apix.Call, Request) (Document, error)
type route struct {
	method, pattern string
	op              Operation
	run             endpoint
}

// Unit returns a dark unit. No handler has a production dependency by default.
func Unit(store Store, cfg Config) (apix.Unit, error) {
	if store == nil {
		return apix.Unit{}, errors.New("reviewworktail requires a store")
	}
	u := apix.Unit{Name: "reviewworktail", Reasons: []apix.Reason{"tail_missing", "tail_conflict", "tail_disabled", "tail_bad_input", "tail_busy"}}
	for _, r := range []route{
		{"GET", "/v1/review/items", Items, store.Review},
		{"POST", "/v1/review/items/{item_id}/answer", Answer, store.Review},
		{"GET", "/v2/review/items", ItemsV2, store.Review},
		{"POST", "/v2/review/items/{item_id}/answer", AnswerV2, store.Review},
		{"POST", "/v1/review/open-loops/{date}/{card_id}/answer", Loop, store.Review},
		{"POST", "/v1/review/changes/{change_id}/undo", Undo, store.Review},
		{"POST", "/v1/review/changes/{change_id}/redo", Redo, store.Review},
		{"GET", "/v1/entities/{entity_id}/page", Page, store.Review},
		{"POST", "/v1/entities/{entity_id}/corrections", Correct, store.Review},
		{"GET", "/v1/conversations/{conversation_id}/entities", Entities, store.Review},
		{"POST", "/v1/staged-tasks", Stage, store.Staged},
		{"DELETE", "/v1/staged-tasks", Clear, store.Staged},
		{"DELETE", "/v1/staged-tasks/{task_id}", Delete, store.Staged},
		{"PATCH", "/v1/staged-tasks/batch-scores", Scores, store.Staged},
		{"POST", "/v1/staged-tasks/promote", Promote, store.Staged},
		{"POST", "/v1/staged-tasks/{task_id}/promote", PromoteID, store.Staged},
		{"POST", "/v1/candidates", Create, store.Candidate},
		{"POST", "/v1/candidates/integrations/drain", Drain, store.Candidate},
		{"POST", "/v1/candidates/from-conversation", Prepare, store.Candidate},
		{"POST", "/v1/candidates/{candidate_id}/accept", Accept, store.Candidate},
		{"GET", "/v1/pending-work", Pending, store.Processing},
		{"POST", "/v1/attention-items/retry-all", RetryAll, store.Processing},
		{"POST", "/v1/attention-items/{item_id}/retry", Retry, store.Processing},
		{"POST", "/v1/work-intents", Intent, store.Workflow},
		{"GET", "/v1/workstreams/{workstream_id}", Detail, store.Workflow},
		{"POST", "/v1/workflow-migrations/task-goal-links", Import, store.Workflow},
	} {
		u.Routes = append(u.Routes, apix.Route{Method: r.method, Pattern: r.pattern, Policy: r.policy(), Handle: r.handler(cfg)})
	}
	return u, nil
}

func (r route) policy() apix.Policy {
	p := apix.Policy{Effect: apix.EffectMutation, Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainActionItems}
	if r.op >= Create && r.op <= Accept || r.op == Intent || r.op == Import {
		p.Headers = []string{"X-Account-Generation", "Idempotency-Key"}
	}
	if r.op == Retry {
		p.Headers = []string{"Idempotency-Key"}
	}
	if r.op == Entities || r.op == Detail {
		p.Effect = apix.EffectPureRead
	}
	if needsBody(r.op) {
		p.MaxBodyBytes = 1 << 20
	}
	if r.op <= Entities {
		p.DataDomain = apix.DomainMemories
		p.RateLimit = apix.RateLimit{Name: "review:read", Max: 120, Window: time.Hour, Subject: apix.SubjectUID, Outage: apix.OutageAllow}
		if r.method != "GET" {
			p.RateLimit.Name = "review:write"
			p.RateLimit.Max = 30
		}
	}
	if r.op >= Pending && r.op <= Retry {
		p.DataDomain = apix.DomainConversations
	}
	return p
}

func (r route) handler(cfg Config) apix.HandlerFunc {
	return func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		if r.op <= Entities && !cfg.Review {
			return apix.Output{}, disabled("review_surface_disabled")
		}
		q, err := r.decode(in)
		if err != nil {
			return apix.Output{}, err
		}
		if r.op == Loop && !cfg.OpenLoops {
			return apix.Output{}, disabled("open_loops_disabled")
		}
		if r.op >= Create && r.op <= Accept && !cfg.Candidates {
			return apix.Output{}, disabled("Not found")
		}
		if r.op == Answer && strings.HasPrefix(q.ID, "agent_proposal:") {
			return apix.Output{}, Conflict("Agent proposals require Review v2")
		}
		q.IncludeTasks = cfg.Candidates
		result, err := r.run(ctx, c, q)
		if err != nil {
			return apix.Output{}, err
		}
		if r.op == Correct {
			return apix.Output{Status: 204}, nil
		}
		return apix.Output{Body: result}, nil
	}
}

func disabled(detail string) error {
	return &apix.Error{Status: 404, Reason: "tail_disabled", Detail: detail}
}

// Conflict reports a stale decision without exposing store errors.
func Conflict(detail string) error {
	return &apix.Error{Status: 409, Reason: "tail_conflict", Detail: detail}
}

// Missing reports an absent owner resource.
func Missing(detail string) error {
	return &apix.Error{Status: 404, Reason: "tail_missing", Detail: detail}
}
