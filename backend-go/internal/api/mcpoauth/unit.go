// Package mcpoauth defines the unmounted MCP and integrations HTTP unit.
package mcpoauth

import (
	"context"
	"encoding/json"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type object = map[string]any
type output = apix.Output

// Credentials are request scoped. Each factory invocation returns operations bound to ctx and the live call.
// Only verified Firebase consent or consumed provider state can supply an
// owner when the public route has no principal.
type Credentials interface {
	CreateKey(string, []string, bool) (object, error)
	Keys() ([]object, error)
	DeleteKey(string) error
	Grants() ([]object, error)
	Revoke(string) (bool, error)
	MemoryAccess(credentialID string, oauth, write bool) (bool, error)
}

// Connections handles tenant settings and one-use exchanges.
type Connections interface {
	Integration(string, object, bool) (object, error)
	Webhook(string, bool, *string) (string, bool, error)
	State(string, bool) (string, string, error)
	Consume(string, string, bool) (string, string, error)
	Consent(string, string, string, string, []string) (string, error)
	Exchange(map[string]string) (object, error)
}

// Storage is bound to one request with its cancellation and deletion fence.
type Storage interface {
	Credentials
	Connections
}

// OAuthProviderClient exchanges a code using configured provider credentials.
type OAuthProviderClient interface {
	ExchangeCode(context.Context, apix.Call, ProviderRequest) (ProviderTokens, error)
}

// ProviderRequest contains only server-selected routing and consumed proof.
type ProviderRequest struct{ Provider, Code, RedirectURI, Verifier string }

// ProviderTokens must never be serialized into a callback response.
type ProviderTokens struct{ AccessToken, RefreshToken, Scope string }

// OutboundWebhookSender validates public targets and pins them again during delivery.
type OutboundWebhookSender interface {
	PublicTarget(context.Context, apix.Call, string) bool
	SetupComplete(context.Context, apix.Call, string, string) (bool, error)
}

// App holds the verified app configuration and authorization decisions.
type App struct {
	Name, Home, SetupURL                              string
	External, PrivateDenied, PaymentRequired, Enabled bool
}

// Accounts verifies identity and enforces deletion and entitlement checks.
type Accounts interface {
	VerifyFirebase(context.Context, apix.Call, string) (string, error)
	App(context.Context, apix.Call, string, string) (App, bool, error)
	Enable(context.Context, apix.Call, string, string) error
}

// Product owns canonical writes, memory grants, locked previews and transcript
// visibility. No raw Firestore document may be returned by this port.
type Product interface {
	Execute(context.Context, apix.Call, Operation) (Result, error)
}

// Operation identifies a product action after transport authorization.
type Operation struct {
	Name, AppID string
	Arguments   object
	RPC         bool
}

// Result is the public product projection and any paging headers.
type Result struct {
	Body    any
	Headers map[string]string
}

// Client describes one registered OAuth client with a hashed secret.
type Client struct {
	Method, SecretHash           string
	Disabled                     bool
	Redirects, Resources, Scopes []string
}

// Ports contains immutable configuration and request-bound dependencies.
type Ports struct {
	Store                                     func(context.Context, apix.Call, string) Storage
	Accounts                                  Accounts
	Provider                                  OAuthProviderClient
	Webhooks                                  OutboundWebhookSender
	Product                                   Product
	Clients                                   map[string]Client
	BaseURL, Issuer, Resource, GoogleClientID string
	GoogleConfigured                          bool
}

const rejected apix.Reason = "mcp_rejected"

// Reasons lists this unit's stable refusal labels.
func Reasons() []apix.Reason { return []apix.Reason{rejected} }
func problem(status int, detail string) *apix.Error {
	return &apix.Error{Status: status, Detail: detail, Reason: rejected}
}
func missing(where, name string) *apix.Error {
	return apix.Invalid(apix.Issue{Type: "missing", Loc: []any{where, name}, Msg: "Field required"})
}
func last(values []string) string {
	if len(values) == 0 {
		return ""
	}
	return values[len(values)-1]
}
func str(o object, k string) string { s := valueOrZero[string](o[k]); return s }
func body(in apix.Input) (object, *apix.Error) {
	var d object
	if len(in.Body) == 0 {
		return nil, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	if err := json.Unmarshal(in.Body, &d); err != nil || d == nil {
		return nil, apix.BadJSON(0)
	}
	return d, nil
}

type handler func(context.Context, apix.Call, apix.Input) (output, error)
type routes []apix.Route

func (r *routes) add(method, path string, auth []apix.AuthClass, surface apix.Surface, domain apix.DataDomain, effect apix.Effect, h handler) {
	policy := apix.Policy{Auth: auth, Surface: surface, DataDomain: domain, Effect: effect, Timeout: apix.TimeoutDefault, Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), MaxBodyBytes: apix.BodyNone}
	if auth[0] == apix.AuthNone {
		policy.Deletion = apix.GateNone
	}
	if method == "POST" || method == "PUT" {
		policy.MaxBodyBytes = 1 << 20
	}
	if path == "/token" {
		policy.Headers = []string{"Content-Type"}
	}
	if surface == apix.SurfaceMCP && auth[0] == apix.AuthMCPKey {
		policy.RateLimit = mcpLimit(method, path)
		policy.Headers = []string{"Accept", "Mcp-Protocol-Version", "Mcp-Method", "Mcp-Name"}
	}
	route := apix.Route{Method: method, Pattern: path, Policy: policy, Handle: apix.Typed(func(i apix.Input) (apix.Input, *apix.Error) { return i, nil }, h, func(o output) output { return o })}
	if auth[0] == apix.AuthSignedToken {
		route.Verify = verifyCSRF
	}
	*r = append(*r, route)
}
func mcpLimit(method, path string) apix.RateLimit {
	limit := apix.RateLimit{Name: "mcp:read", Subject: apix.SubjectAppKey, Max: 300, Window: time.Hour, Outage: apix.OutageRefuse}
	switch {
	case strings.Contains(path, "memories"):
		limit.Name = "mcp:memories_read"
		limit.Max = 120
		if method != "GET" {
			limit.Name = "mcp:memories_write"
		}
	case !strings.Contains(path, "conversations"):
		if method != "POST" {
			return apix.NoRateLimit()
		}
		limit.Name = "mcp:sse"
		limit.Max = 2000
		limit.Subject = apix.SubjectUID
	}
	return limit
}

const (
	read  = apix.EffectPureRead
	write = apix.EffectMutation
)

func user() []apix.AuthClass   { return []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID} }
func public() []apix.AuthClass { return []apix.AuthClass{apix.AuthNone} }
func mcp() []apix.AuthClass    { return []apix.AuthClass{apix.AuthMCPKey, apix.AuthMCPOAuth} }

// Unit builds a dark route set without installing it.
func Unit(p Ports) apix.Unit {
	if p.Issuer == "" {
		p.Issuer = "https://api.omi.me"
	}
	if p.Resource == "" {
		p.Resource = "https://api.omi.me/v1/mcp"
	}
	p.Resource = strings.TrimSuffix(strings.TrimRight(p.Resource, "/"), "/sse")
	var r routes
	r.management(p)
	r.discovery(p)
	r.data(p)
	r.add("GET", "/v2/integrations/{app_key}/callback", public(), apix.SurfaceOAuth, apix.DomainCredentials, write, p.callback)
	r.add("GET", "/v1/oauth/authorize", public(), apix.SurfaceOAuth, apix.DomainAuth, read, p.appAuthorize)
	r.add("POST", "/v1/oauth/token", []apix.AuthClass{apix.AuthSignedToken}, apix.SurfaceOAuth, apix.DomainAuth, write, p.appToken)
	r.add("POST", "/token", public(), apix.SurfaceOAuth, apix.DomainAuth, write, p.token)
	r.add("GET", "/authorize", public(), apix.SurfaceOAuth, apix.DomainAuth, read, p.authorize(false))
	r.add("POST", "/authorize", public(), apix.SurfaceOAuth, apix.DomainAuth, write, p.authorize(true))
	return apix.Unit{Name: "gp-mcp-oauth", Reasons: Reasons(), Routes: r}
}
func (r *routes) management(p Ports) {
	add := func(method, path string, e apix.Effect, h handler) {
		r.add(method, path, user(), apix.SurfaceFirstPartyApp, apix.DomainCredentials, e, h)
	}
	add("GET", "/v1/mcp/keys", read, p.keys)
	add("POST", "/v1/mcp/keys", write, p.createKey)
	add("GET", "/v1/mcp/keys/scopes", read, constant(output{Body: connector("mcp_api_key")}))
	add("DELETE", "/v1/mcp/keys/{key_id}", write, p.deleteKey)
	add("GET", "/v1/mcp/oauth/grants", read, p.grants)
	add("DELETE", "/v1/mcp/oauth/grants/{grant_id}", write, p.revoke)
	const base = "/v1/integrations/{app_key}"
	add("GET", base, read, p.status)
	add("PUT", base, write, p.connect)
	add("DELETE", base, write, p.disconnect)
	add("GET", base+"/oauth-url", write, p.oauthURL)
	const hook = "/v1/users/developer/webhook/{wtype}"
	add("GET", hook, read, p.webhook("get"))
	add("POST", hook, write, p.webhook("set"))
	add("POST", hook+"/enable", write, p.webhook("enable"))
	add("POST", hook+"/disable", write, p.webhook("disable"))
	add("GET", "/v1/users/developer/webhooks/status", write, p.webhookStatus)
}
func constant(o output) handler {
	return func(context.Context, apix.Call, apix.Input) (output, error) { return o, nil }
}

func valueOrZero[T any](v any) T {
	if x, ok := v.(T); ok {
		return x
	}
	var zero T
	return zero
}
