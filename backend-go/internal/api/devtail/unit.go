// Package devtail owns developer mutations and search, with no production mount.
package devtail

import (
	"context"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Document is a projected response or a validated set of fields.
type Document = map[string]any

// Change holds one validated mutation, including empty batches.
type Change struct {
	Resource, Method, ID        string
	Batch, Progress, Keyed, MCP bool
	Rows                        []Document
}

// Search is the bounded query passed to the index adapter.
type Search struct {
	Query                 string
	Limit                 int
	Start, End            *time.Time
	Conversations, Vector bool
}

// Store executes tenant operations under the caller's deletion fence.
type Store interface {
	Take(context.Context, apix.Call, apix.RateLimit) error
	Change(context.Context, apix.Call, Change) (Document, error)
	Search(context.Context, apix.Call, Search) (Document, error)
}

// Refuse maps expected application errors to the declared metric label.
func Refuse(status int, detail string) *apix.Error {
	return &apix.Error{Status: status, Reason: "developer_refused", Detail: detail}
}

const root = "/v1/dev/user/"

type resource struct {
	name, path, id, limit string
	max                   int
	domain                apix.DataDomain
}

func (r resource) policy(read, body bool) apix.Policy {
	p := apix.Policy{Auth: []apix.AuthClass{apix.AuthDevAPIKey},
		Surface:      apix.SurfaceDeveloperAPI,
		DataDomain:   r.domain,
		Deletion:     apix.GateEnforced,
		Effect:       apix.EffectMutation,
		Timeout:      apix.TimeoutDefault,
		MaxBodyBytes: apix.BodyNone,
		RateLimit:    apix.NoRateLimit()}
	if body {
		p.MaxBodyBytes = 1 << 20
	}
	if r.name == "keys" {
		p.Auth = []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}
		return p
	}
	if read {
		// Credential lookup can persist last_used_at on a cache miss.
		r.limit = r.name + "_read"
		if r.name == "conversations" {
			r.max = 60
			r.limit = "conversation_reads_total"
		}
	}
	p.RateLimit = apix.RateLimit{Name: "dev:" + r.limit, Subject: apix.SubjectCustom, Max: r.max, Window: time.Hour, Outage: apix.OutageRefuse}
	return p
}

// Unit builds all nineteen routes without registering a listener.
func Unit(s Store) apix.Unit {
	m := resource{"memories", root + "memories", "memory_id", "memories", 120, apix.DomainMemories}
	a := resource{"action_items", root + "action-items", "action_item_id", "action_items_write", 120, apix.DomainActionItems}
	c := resource{"conversations", root + "conversations", "conversation_id", "conversations", 25, apix.DomainConversations}
	g := resource{"goals", root + "goals", "goal_id", "goals_write", 120, apix.DomainActionItems}
	k := resource{"keys", "/v1/dev/keys", "key_id", "", 0, apix.DomainCredentials}
	routes := []apix.Route{m.search(s, false), m.search(s, true), c.search(s, false)}
	for _, r := range []resource{m, a, c, g, k} {
		item := "/{" + r.id + "}"
		if r != c {
			routes = append(routes, r.write(s, "POST", ""))
		}
		if r == m || r == a {
			routes = append(routes, r.write(s, "POST", "/batch"))
		}
		if r != k {
			routes = append(routes, r.write(s, "PATCH", item))
		}
		if r == g {
			routes = append(routes, r.write(s, "PATCH", item+"/progress"))
		}
		routes = append(routes, r.write(s, "DELETE", item))
	}
	return apix.Unit{Name: "devtail", Reasons: []apix.Reason{"developer_refused"}, Routes: routes}
}

func (r resource) allowed(call apix.Call, access string) bool {
	p := call.Principal()
	if r.name == "keys" {
		return p.Class == apix.AuthFirebaseUser || p.Class == apix.AuthAdminKeyUID
	}
	return p.Class == apix.AuthDevAPIKey && (slices.Contains(p.Scopes, r.name+":"+access) || p.Scopes == nil && access == "read")
}

func (r resource) write(s Store, method, suffix string) apix.Route {
	progress := suffix == "/{goal_id}/progress"
	if suffix == "/batch" && r.name == "memories" {
		r.limit = "memories_batch"
		r.max = 15
	}
	policy := r.policy(false, method != "DELETE" && !progress)
	createsRows := method == "POST" && (r.name == "memories" || r.name == "action_items")
	if createsRows {
		policy.Headers = []string{"Idempotency-Key"}
	}
	decode := func(in apix.Input) (Change, *apix.Error) {
		w := Change{Method: method, Resource: r.name, Batch: suffix == "/batch", Progress: progress}
		if createsRows && in.Header != nil {
			w.Keyed = strings.TrimSpace(in.Header("Idempotency-Key")) != ""
		}
		if method != "POST" {
			w.ID = in.Path(r.id)
		}
		return decodeChange(in, w)
	}
	execute := func(ctx context.Context, call apix.Call, w Change) (Document, error) {
		if !r.allowed(call, "write") {
			return nil, Refuse(403, "Insufficient permissions. Required scope: "+r.name+":write")
		}
		if err := r.charge(ctx, call, s, w); err != nil {
			return nil, err
		}
		return s.Change(ctx, call, w)
	}
	encode := func(d Document) apix.Output {
		if method == "DELETE" && r.name == "keys" {
			return apix.Output{Status: 204}
		}
		return apix.Output{Body: d}
	}
	return apix.Route{Method: method, Pattern: r.path + suffix, Policy: policy, Handle: apix.Typed(decode, execute, encode)}
}

func (r resource) search(s Store, vector bool) apix.Route {
	path := r.path + "/search"
	if vector {
		path = r.path + "/vector/search"
	}
	decode := func(in apix.Input) (Search, *apix.Error) { return decodeSearch(in, r.name == "conversations", vector) }
	run := func(ctx context.Context, call apix.Call, q Search) (Document, error) {
		if !r.allowed(call, "read") {
			return nil, Refuse(403, "Insufficient permissions. Required scope: "+r.name+":read")
		}
		limit := r.policy(true, false).RateLimit
		if err := s.Take(ctx, call, limit); err != nil {
			return nil, err
		}
		if q.Conversations {
			limit.Name = "dev:conversations_read"
			if err := s.Take(ctx, call, limit); err != nil {
				return nil, err
			}
		}
		return s.Search(ctx, call, q)
	}
	return apix.Route{Method: "GET", Pattern: path, Policy: r.policy(true, false), Handle: apix.Typed(decode, run, func(d Document) apix.Output { return apix.Output{Body: d} })}
}

func (r resource) charge(ctx context.Context, call apix.Call, s Store, w Change) error {
	if r.name == "keys" {
		return nil
	}
	limit := r.policy(false, false).RateLimit
	if err := s.Take(ctx, call, limit); err != nil {
		return err
	}
	if r.name == "memories" && w.Method == post && !w.Batch {
		limit.Name, limit.Max, limit.Window = "dev:memories_write_burst", 30, time.Minute
		return s.Take(ctx, call, limit)
	}
	return nil
}

// KeyWrites exposes only the Firebase credential mutations to apid.
func KeyWrites(s Store, defaults, supported, readOnly []string, created func(context.Context, apix.Call, string)) apix.Unit {
	u := apix.Unit{Name: "developer-key-writes", Reasons: []apix.Reason{"developer_refused"}}
	for _, kind := range []string{"dev", "mcp"} {
		path := "/v1/" + kind + "/keys"
		r := resource{"keys", path, "key_id", "", 0, apix.DomainCredentials}
		for _, method := range []string{post, remove} {
			policy := r.policy(false, method == post)
			policy.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
			if kind == "mcp" {
				policy.Surface = apix.SurfaceMCP
			}
			pattern := path
			if method == post {
				policy.JSONBody = true
				policy.Headers = []string{"Content-Type"}
			} else {
				pattern += "/{key_id}"
			}
			handle := keyHandler(s, kind, method, defaults, supported, readOnly, created)
			u.Routes = append(u.Routes, apix.Route{Method: method, Pattern: pattern, Policy: policy, Handle: handle})
		}
	}
	return u
}

func keyHandler(s Store, kind, method string, defaults, supported, readOnly []string, created func(context.Context, apix.Call, string)) apix.HandlerFunc {
	return func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		w := Change{Resource: "keys", Method: method, MCP: kind == "mcp"}
		if method == remove {
			w.ID = in.Path("key_id")
			_, err := s.Change(ctx, c, w)
			return apix.Output{Status: 204, Header: map[string]string{"Content-Type": "application/json"}}, err
		}
		body, err := apix.ModelObject(in)
		if err != nil {
			return apix.Output{}, err
		}
		fields, bad := creationFields(body, w.MCP, defaults, supported)
		if bad != nil {
			return apix.Output{}, bad
		}
		w.Rows = []Document{fields}
		result, err := s.Change(ctx, c, w)
		if err == nil && w.MCP {
			if created != nil {
				created(ctx, c, str(fields["name"]))
			}
			result["connector_access"] = Document{"client_ids": []string{}, "required_scopes": []string{}, "default_scopes": readOnly}
		}
		return apix.Output{Body: result}, err
	}
}
