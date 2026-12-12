// Package userdatawrite declares the unmounted user-data mutations.
package userdatawrite

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Document contains only decoded, allowlisted input or a public response.
type Document = map[string]any

// Command describes one authenticated mutation. The owner always comes from Call.
type Command struct {
	Op, ID, Value string
	Fields        Document
	Items         []Document
	IDs           []string
}

// Store commits a complete mutation under the caller's deletion fence.
type Store interface {
	Write(context.Context, apix.Call, Command) (Document, error)
}

// Refusal reports a domain failure without exposing storage errors.
func Refusal(status int, detail string) *apix.Error {
	return &apix.Error{Status: status, Reason: "userdata_refused", Detail: detail}
}

type definition struct {
	method, path, op, bucket string
	limit                    int
	body                     bool
}

func (d definition) policy() apix.Policy {
	p := apix.Policy{Effect: apix.EffectMutation, Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainMemories}
	if d.body {
		p.MaxBodyBytes = 4 << 20
	}
	if d.limit > 0 {
		p.RateLimit = apix.RateLimit{Name: d.bucket, Subject: apix.SubjectUID, Max: d.limit, Window: time.Hour, Outage: apix.OutageAllow}
	} else {
		p.DataDomain = apix.DomainActionItems
	}
	return p
}

// Unit builds only routes without an existing owner.
func Unit(s Store) apix.Unit {
	u := apix.Unit{Name: "userdatawrite", Reasons: []apix.Reason{"userdata_refused"}}
	for _, d := range []definition{
		{"POST", "/v3/memories/batch", "create", "memories:batch", 30, true},
		{"POST", "/v3/memory-imports/batch", "import", "memory_imports:batch", 60, true},
		{"POST", "/v3/memories/review-queue/{review_id}/resolve", "resolve", "memories:review", 120, true},
		{"DELETE", "/v3/memories/batch", "batch", "memories:delete_batch", 10, true},
		{"DELETE", "/v3/memories/{memory_id}", "delete", "memories:delete", 60, false},
		{"DELETE", "/v3/memories", "clear", "memories:delete_all", 2, false},
		{"POST", "/v3/memories/{memory_id}/review", "review", "memories:modify", 120, false},
		{"POST", "/v3/memories/{memory_id}/revert", "revert", "memories:modify", 120, true},
		{"PATCH", "/v3/memories/{memory_id}", "edit", "memories:modify", 120, true},
		{"PATCH", "/v3/memories/{memory_id}/visibility", "visibility", "memories:modify", 120, true},
		{"PATCH", "/v3/memories/{memory_id}/read", "read", "memories:modify", 120, true},
		{"PATCH", "/v3/memories/{memory_id}/baseline", "baseline", "memories:modify", 120, false},
		{"DELETE", "/v1/conversations/{conversation_id}/action-items", "actions", "", 0, false},
	} {
		u.Routes = append(u.Routes, apix.Route{Method: d.method, Pattern: d.path, Policy: d.policy(), Handle: handler(s, d.op)})
	}
	return u
}

// SingleCreate supplies the persistence handler for a future pilot handoff.
// Registering it here would duplicate the pilot's POST.
func SingleCreate(s Store) apix.HandlerFunc { return handler(s, "single") }

func handler(s Store, op string) apix.HandlerFunc {
	return func(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
		c, bad := decode(op, in)
		if bad != nil {
			return apix.Output{}, bad
		}
		body, err := s.Write(ctx, call, c)
		out := apix.Output{Body: body}
		if op == "revert" {
			out.Header = map[string]string{"Cache-Control": "no-store"}
		}
		return out, err
	}
}
