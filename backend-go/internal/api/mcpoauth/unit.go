// Package mcpoauth defines hosted MCP reads and discovery routes.
package mcpoauth

import (
	"context"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type object = map[string]any
type output = apix.Output

// Product executes admitted MCP reads and returns their public projections.
type Product interface {
	Execute(context.Context, apix.Call, Operation) (Result, error)
}

// Operation identifies a product action after transport authorization.
type Operation struct {
	Name      string
	Arguments object
	RPC       bool
}

// Result is the public product projection and any paging headers.
type Result struct {
	Body    any
	Headers map[string]string
}

// Ports binds hosted reads to a verified product and its limiter.
type Ports struct {
	Issuer   string
	registry registry
	hosted   HostedProduct
	events   bool // Only advertise subscriptions when writes can reach Python.
}

const rejected apix.Reason = "mcp_rejected"

// Reasons lists this unit's stable refusal labels.
func Reasons() []apix.Reason { return []apix.Reason{rejected} }
func problem(status int, detail string) *apix.Error {
	return &apix.Error{Status: status, Detail: detail, Reason: rejected}
}
func last(values []string) string {
	if len(values) == 0 {
		return ""
	}
	return values[len(values)-1]
}
func str(o object, k string) string { s := valueOrZero[string](o[k]); return s }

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
	if surface == apix.SurfaceMCP && auth[0] == apix.AuthMCPKey {
		policy.RateLimit = mcpLimit(method, path)
		policy.Headers = []string{"Accept", "Mcp-Protocol-Version", "Mcp-Method", "Mcp-Name"}
	}
	route := apix.Route{Method: method, Pattern: path, Policy: policy, Handle: apix.Typed(func(i apix.Input) (apix.Input, *apix.Error) { return i, nil }, h, func(o output) output { return o })}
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
		// Python's inline UID limiter allows Redis outages only after auth.
		limit.Outage = apix.OutageAllow
		limit.Max = 2000
		limit.Subject = apix.SubjectUID
	}
	return limit
}

const read = apix.EffectPureRead

func public() []apix.AuthClass { return []apix.AuthClass{apix.AuthNone} }
func mcp() []apix.AuthClass    { return []apix.AuthClass{apix.AuthMCPKey, apix.AuthMCPOAuth} }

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
