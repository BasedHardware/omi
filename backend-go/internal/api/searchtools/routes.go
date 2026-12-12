// Package searchtools owns the dark search, tools and notification endpoints.
package searchtools

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Object is a JSON object at a service boundary.
type Object = map[string]any

// Store provides tenant reads, task transactions and notification checks.
type Store interface {
	Authorize(context.Context, apix.Call, Surface) (Grant, error)
	Overview(context.Context, apix.Call) (Object, error)
	Tasks(context.Context, apix.Call, Filters) (Result, error)
	Save(context.Context, apix.Call, string, Change) (string, error)
	CheckTarget(context.Context, apix.Call, string) error
	Reserve(context.Context, apix.Call, string) (map[string]string, error)
}

// Ports supplies the services used by Unit.
type Ports struct {
	Store         Store
	Retrieval     Retrieval
	Agents        Agents
	Memory        Memory
	Vectors       Vectors
	Notifications Notifications
	// AppKey checks an app-bound digest against an immutable credential snapshot.
	AppKey func(string, [32]byte) bool
}

func (p Ports) overview(ctx context.Context, c apix.Call, _ apix.Input) (apix.Output, error) {
	v, e := p.Store.Overview(ctx, c)
	return apix.Output{Body: v}, e
}

// Unit declares routes only. Credential headers stay inside apix admission.
func Unit(p Ports) apix.Unit {
	u := apix.Unit{Name: "searchtools", Reasons: Reasons()}
	add := func(method, path string, domain apix.DataDomain, rate string, mutate bool, h apix.HandlerFunc) {
		policy := apix.Policy{Effect: apix.EffectPureRead, Auth: []apix.AuthClass{apix.AuthFirebaseUser}, Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone, Surface: apix.SurfaceFirstPartyApp, DataDomain: domain}
		if method != "GET" {
			policy.MaxBodyBytes = 1 << 20
		}
		if mutate {
			policy.Effect = apix.EffectMutation
		}
		if rate != "" {
			maxCalls := 60
			if rate == "agent:execute_tool" {
				maxCalls = 120
			}
			policy.RateLimit = apix.RateLimit{Name: rate, Max: maxCalls, Window: time.Hour, Subject: apix.SubjectUID, Outage: apix.OutageRefuse}
		}
		u.Routes = append(u.Routes, apix.Route{Method: method, Pattern: path, Policy: policy, Handle: h})
	}
	const search = "tools:search"
	const mutate = "tools:mutate"
	add("GET", "/v1/search/overview", apix.DomainConversations, "", false, p.overview)
	add("GET", "/v1/tools/conversations", apix.DomainConversations, "", false, p.list("get_conversations"))
	add("POST", "/v1/tools/conversations/search", apix.DomainConversations, search, false, p.search("search_conversations"))
	add("POST", "/v1/tools/conversations/search-chunks", apix.DomainConversations, search, false, p.search("search_conversation_chunks"))
	add("GET", "/v1/tools/memories", apix.DomainMemories, "", false, p.list("get_memories"))
	add("POST", "/v1/tools/memories/search", apix.DomainMemories, search, false, p.search("search_memories"))
	add("GET", "/v1/tools/action-items", apix.DomainActionItems, "", false, p.list("get_action_items"))
	add("POST", "/v1/tools/action-items", apix.DomainActionItems, mutate, true, p.save(false))
	add("PATCH", "/v1/tools/action-items/{action_item_id}", apix.DomainActionItems, mutate, true, p.save(true))
	add("POST", "/v1/tools/calendar-events", apix.DomainApps, mutate, true, p.calendar)
	add("GET", "/v1/agent/tools", apix.DomainApps, "", false, p.tools)
	add("POST", "/v1/agent/execute-tool", apix.DomainApps, "agent:execute_tool", true, p.execute)
	add("GET", "/memory/search", apix.DomainMemories, "", false, p.product(Default))
	add("GET", "/memory/vector/search", apix.DomainMemories, "", true, p.product(Vector))
	add("GET", "/memory/archive/search", apix.DomainMemories, "", false, p.product(Archive))
	admin := apix.Policy{Auth: []apix.AuthClass{apix.AuthAdminKey}, Surface: apix.SurfaceAdmin, DataDomain: apix.DomainUserProfile, Effect: apix.EffectMutation, Deletion: apix.GateNone, MaxBodyBytes: 1 << 20, Timeout: apix.TimeoutDefault, RateLimit: apix.NoRateLimit()}
	app := admin
	app.Auth = []apix.AuthClass{apix.AuthSignedToken}
	app.Surface = apix.SurfaceDeveloperAPI
	app.Deletion = apix.GateEnforced
	app.DataDomain = apix.DomainApps
	u.Routes = append(u.Routes, apix.Route{Method: "POST", Pattern: "/v1/notification", Policy: admin, Handle: p.direct}, apix.Route{Method: "POST", Pattern: "/v1/integrations/notification", Policy: app, Verify: p.verify, Handle: p.integration})
	return u
}

func reject(status int, detail any) *apix.Error {
	return &apix.Error{Status: status, Reason: rejected, Detail: detail}
}

const rejected apix.Reason = "searchtools_rejected"

// Reasons lists unit-specific request refusals.
func Reasons() []apix.Reason { return []apix.Reason{rejected} }
