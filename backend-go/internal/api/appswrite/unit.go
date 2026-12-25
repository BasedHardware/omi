// Package appswrite owns the dark apps mutation routes.
package appswrite

import (
	"context"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

type data = map[string]any

// Catalog is the request-scoped document store.
type Catalog interface {
	Lookup(string) (data, bool, error)
	Create(string, data) error
	Change(string, data, data, bool, bool) error
	Key(string, string, data, data) (bool, error)
	Persona() (data, error)
	Username(string, bool) (string, error)
}

// Activity updates the persistent review mirror and install counters.
type Activity interface {
	Install(string, bool, bool) (bool, error)
	Paid(string) (bool, error)
	Reviews(string) (map[string]data, error)
	SaveReview(string, string, data, data) error
}

// Store binds both persistence ports to one authenticated request.
type Store interface {
	Catalog
	Activity
}

// Billing isolates Stripe writes and marketplace reviewer exemptions.
type Billing interface {
	PaymentLink(context.Context, apix.Call, string, data, data) error
	Reviewer(string) bool
}

// Media isolates storage, profile lookup and generated compute.
type Media interface {
	Logo(context.Context, apix.Call, string, string, []byte) (string, error)
	Profile(context.Context, apix.Call) (string, string, error)
	Generate(context.Context, apix.Call, data, bool, bool) (string, string, error)
}

// Integrations owns setup probes, endpoint validation, manifest retrieval and push.
type Integrations interface {
	Setup(context.Context, apix.Call, string, data) (bool, error)
	Reenable(context.Context, apix.Call, string, data, data) error
	Manifest(context.Context, apix.Call, string, bool) (data, error)
	Notify(context.Context, apix.Call, string, string, string, string)
}

// Offline is an explicit dark adapter. It never grants payment or network access.
type Offline struct{}

// PaymentLink leaves billing untouched.
func (Offline) PaymentLink(context.Context, apix.Call, string, data, data) error { return nil }

// Reviewer grants no exemptions.
func (Offline) Reviewer(string) bool { return false }

// Logo returns a local placeholder.
func (Offline) Logo(_ context.Context, _ apix.Call, id, _ string, _ []byte) (string, error) {
	return "offline://" + id, nil
}

// Profile supplies the anonymous fallback.
func (Offline) Profile(context.Context, apix.Call) (string, string, error) { return "", "", nil }

// Generate returns deterministic placeholders.
func (Offline) Generate(_ context.Context, _ apix.Call, d data, _, _ bool) (string, string, error) {
	return "Offline persona", str(d, "name"), nil
}

// Setup refuses unverified connections.
func (Offline) Setup(context.Context, apix.Call, string, data) (bool, error) {
	return false, refuse(503, "Unable to verify app setup. Try again, or contact the app developer if this continues.")
}

// Reenable refuses unchecked endpoints.
func (Offline) Reenable(context.Context, apix.Call, string, data, data) error {
	return refuse(503, "Endpoint verification unavailable")
}

// Manifest does no network I/O.
func (Offline) Manifest(_ context.Context, _ apix.Call, _ string, force bool) (map[string]any, error) {
	if !force {
		return map[string]any{}, nil
	}
	return nil, refuse(502, "Failed to fetch manifest from external URL")
}

// Notify suppresses push delivery.
func (Offline) Notify(context.Context, apix.Call, string, string, string, string) {}

// Ports contains dependencies supplied by the composition root.
type Ports struct {
	Open         func(context.Context, apix.Call) Store
	Clock        clock.Clock
	Billing      Billing
	Media        Media
	Integrations Integrations
}

const (
	denied             = "You are not authorized to perform this action"
	reason apix.Reason = "app_mutation_refused"
)

func refuse(status int, detail string) *apix.Error {
	return &apix.Error{Status: status, Reason: reason, Detail: detail}
}

func ok() data { return data{"status": "ok"} }
func str(d data, k string) string {
	v, ok := d[k].(string)
	if !ok {
		return ""
	}
	return v
}

func obj(v any) data {
	d, ok := v.(data)
	if !ok {
		return nil
	}
	return d
}

func list(v any) []any {
	x, ok := v.([]any)
	if !ok {
		return nil
	}
	return x
}

func has(v any, item string) bool {
	for _, x := range list(v) {
		if x == item {
			return true
		}
	}
	return false
}

func mcp(d data) bool     { return str(obj(d["external_integration"]), "mcp_server_url") != "" }
func valid(s string) bool { return s != "" && s != "." && s != ".." && !strings.Contains(s, "/") }

type request struct {
	op, id, key string
	body        data
	file        []byte
}
type action struct {
	Ports
	Store
	request
	uid    string
	now    time.Time
	app    data
	tester bool
}

// Unit declares the routes without mounting any of them.
func Unit(p Ports) apix.Unit {
	if p.Billing == nil {
		p.Billing = Offline{}
	}
	if p.Media == nil {
		p.Media = Offline{}
	}
	if p.Integrations == nil {
		p.Integrations = Offline{}
	}
	route := func(method, path, op string, limit int64) apix.Route {
		policy := apix.Policy{
			Effect:   apix.EffectMutation,
			Auth:     []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
			Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(),
			Timeout: apix.TimeoutDefault, MaxBodyBytes: limit,
			Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainApps,
		}
		if limit == formLimit {
			policy.Headers = []string{"Content-Type"}
		}
		return apix.Route{Method: method, Pattern: "/v1/" + path, Policy: policy, Handle: apix.Typed(decode(op), p.handle, func(d data) apix.Output { return apix.Output{Body: d} })}
	}
	const none = apix.BodyNone
	return apix.Unit{Name: "apps-write", Reasons: Reasons(), Routes: []apix.Route{
		route("POST", "apps/enable", "enable", none),
		route("POST", "apps/disable", "disable", none),
		route("POST", "apps/review", "review", 1<<20),
		route("PATCH", "apps/{app_id}/review", "edit", 1<<20),
		route("PATCH", "apps/{app_id}/review/reply", "reply", 1<<20),
		route("POST", "apps", "create", formLimit),
		route("PATCH", "apps/{app_id}", "update", formLimit),
		route("DELETE", "apps/{app_id}", "delete", none),
		route("PATCH", "apps/{app_id}/change-visibility", "visibility", none),
		route("POST", "apps/{app_id}/keys", "issue", none),
		route("DELETE", "apps/{app_id}/keys/{key_id}", "revoke", none),
		route("POST", "personas", "persona", formLimit),
		route("PATCH", "personas/{persona_id}", "editPersona", formLimit),
		route("POST", "user/persona", "defaultPersona", none),
		route("POST", "apps/{app_id}/refresh-manifest", "refresh", none),
	}}
}

func (p Ports) handle(ctx context.Context, c apix.Call, r request) (data, error) {
	if err := c.Err(); err != nil {
		return nil, err
	}
	a := action{Ports: p, Store: p.Open(ctx, c), request: r, uid: c.Tenant(), now: p.Clock.Now().UTC()}
	if r.id == "" {
		return a.create(ctx, c)
	}
	app, tester, err := a.Lookup(r.id)
	if err != nil {
		return nil, err
	}
	if requiresModel(r.op) && !usable(app) {
		app = nil
	}
	a.app, a.tester = app, tester
	if r.op == "disable" {
		return a.install(false)
	}
	if app == nil {
		if r.op == "editPersona" {
			return nil, refuse(404, "Persona not found")
		}
		return nil, refuse(404, "App not found")
	}
	switch r.op {
	case "enable":
		return a.enable(ctx, c)
	case "review", "edit", "reply":
		return a.review(ctx, c)
	default:
		return a.owner(ctx, c)
	}
}

func (a action) owner(ctx context.Context, c apix.Call) (data, error) {
	if a.app["uid"] != a.uid {
		switch a.op {
		case "issue":
			return nil, refuse(403, "You are not authorized to create API keys for this app")
		case "revoke":
			return nil, refuse(403, "You are not authorized to delete API keys for this app")
		}
		return nil, refuse(403, denied)
	}
	switch a.op {
	case "issue", "revoke":
		return a.keyChange()
	case "delete":
		return ok(), a.Change(a.id, a.app, nil, a.app["approved"] == true, false)
	case "refresh":
		return a.refresh(ctx, c)
	default:
		return a.update(ctx, c)
	}
}

func requiresModel(op string) bool {
	switch op {
	case "enable", "disable", "review", "edit", "reply", "visibility":
		return true
	default:
		return false
	}
}

func usable(d data) bool {
	for _, key := range []string{"id", "name", "category", "author", "image", "description"} {
		if _, ok := d[key].(string); !ok {
			return false
		}
	}
	return fieldType("capabilities", d["capabilities"])
}

// Reasons declares the unit's refusal label for shell metrics.
func Reasons() []apix.Reason { return []apix.Reason{reason} }
