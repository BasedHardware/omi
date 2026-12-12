package mcprest

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	reasonBadRequest    apix.Reason = "mcp_bad_request"
	reasonIndexBuilding apix.Reason = "mcp_index_building"
	unknownDetail                   = "Unknown or revoked MCP API key. The key is well formed, so it was revoked, replaced by a newer key for the same agent, or never existed; retrying it will not help. Ask the user for a new key from the Omi app (Settings -> Connect an Agent), or connect with MCP OAuth instead."
)

// UnknownKey is the shared refusal for lookup and touch revocations.
func UnknownKey() *apix.Error {
	return &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: unknownDetail}
}

// AuthUnavailable is the fail-closed response for an unreadable auth authority.
func AuthUnavailable() *apix.Error {
	return &apix.Error{
		Status: 503, Reason: apix.ReasonAuthUnavailable,
		Detail: map[string]any{"code": "auth_unavailable", "retryable": true},
		Header: map[string]string{"Retry-After": "1"},
	}
}

func readLimit() apix.RateLimit {
	return apix.RateLimit{Name: "mcp:read", Subject: apix.SubjectAppKey, Max: 300, Window: time.Hour, Outage: apix.OutageRefuse}
}

// Reasons lists every refusal emitted by these routes beyond the shell's reasons.
func Reasons() []apix.Reason { return []apix.Reason{reasonBadRequest, reasonIndexBuilding} }

// Unit constructs the two unregistered Slice 1 routes.
func Unit(deps Deps) (apix.Unit, error) {
	if deps.Goals == nil || deps.ActionItems == nil || deps.KeyUse == nil || deps.Key == nil || deps.Limits == nil {
		return apix.Unit{}, errors.New("mcprest: goals, action items, key use, key reference and limiter are required")
	}
	return apix.Unit{
		Name:    "mcp",
		Reasons: Reasons(),
		Routes: []apix.Route{
			deps.route("/v1/mcp/goals", "goals.read", deps.goals),
			deps.route("/v1/mcp/action-items", "action_items.read", deps.actionItems),
		},
	}, nil
}

type readHandler func(context.Context, apix.Call, KeyRef, apix.Input) (apix.Output, error)

func (d Deps) route(pattern, scope string, read readHandler) apix.Route {
	policy := apix.Policy{Effect: apix.EffectMutation,
		Auth: []apix.AuthClass{apix.AuthMCPKey}, Deletion: apix.GateEnforced,
		RateLimit: readLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone,
		Surface: apix.SurfaceMCP, DataDomain: apix.DomainActionItems,
	}
	// Apix gates and runs fences before calling the handler. Stage scope and limiter together
	// here until apix can run the scope step before its built-in app-key limiter.
	// Only the declaration is custom. admit still charges the shared mcp:read counter.
	policy.RateLimit.Name = "mcp:scoped_read"
	policy.RateLimit.Subject = apix.SubjectCustom
	return apix.Route{
		Method: "GET", Pattern: pattern, Policy: policy,
		Handle: apix.Typed(
			func(in apix.Input) (apix.Input, *apix.Error) { return in, nil },
			func(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
				key, err := d.admit(ctx, call, scope)
				if err != nil {
					return apix.Output{}, err
				}
				return read(ctx, call, key, in)
			},
			func(out apix.Output) apix.Output { return out },
		),
	}
}

func (d Deps) admit(ctx context.Context, call apix.Call, scope string) (KeyRef, error) {
	p := call.Principal()
	if p.Class != apix.AuthMCPKey || !slices.Contains(p.Scopes, scope) {
		return KeyRef{}, &apix.Error{Status: 403, Reason: apix.ReasonForbidden,
			Detail: "Insufficient permissions. Required scope: " + scope}
	}
	key, ok := d.Key(ctx, call)
	if !ok || p.RateKey == "" {
		return KeyRef{}, AuthUnavailable()
	}
	count, err := d.Limits.Take(ctx, call, readLimit(), p.RateKey)
	if err != nil {
		return KeyRef{}, &apix.Error{Status: 503, Reason: apix.ReasonLimiterUnavailable, Detail: "Rate limiter unavailable"}
	}
	if count.Current > count.Max && !count.Shadow {
		seconds := strconv.FormatInt(max(0, count.TTLSeconds), 10)
		return KeyRef{}, &apix.Error{
			Status: 429, Reason: apix.ReasonRateLimited, Detail: "Rate limit exceeded. Try again in " + seconds + "s.",
			Header: map[string]string{
				"Retry-After": seconds, "X-RateLimit-Remaining": "0", "X-RateLimit-Limit": strconv.FormatInt(count.Max, 10),
			},
		}
	}
	return key, nil
}

func (d Deps) touch(ctx context.Context, call apix.Call, key KeyRef) error {
	if !key.Fresh {
		return nil
	}
	err := d.KeyUse.Touch(ctx, call, key)
	switch {
	case errors.Is(err, ErrKeyRevoked):
		return UnknownKey()
	case errors.Is(err, ErrAuthUnavailable):
		return AuthUnavailable()
	default:
		return err
	}
}

func badRequest(format string, args ...any) *apix.Error {
	return &apix.Error{Status: 400, Reason: reasonBadRequest, Detail: fmt.Sprintf(format, args...)}
}

func actionReadError(err error) error {
	if errors.Is(err, ErrIndexBuilding) {
		return &apix.Error{
			Status: 503, Reason: reasonIndexBuilding, Header: map[string]string{"Retry-After": "60"},
			Detail: "Action items aren't queryable right now because a search index is still being built. Retry in a few minutes.",
		}
	}
	return err
}
