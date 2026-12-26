package voiceproxy

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// AgentInbox addresses prompts routed to the authenticated MCP key.
type AgentInbox interface {
	Pending(context.Context, apix.Call, string, int64) (time.Time, time.Time, []string, error)
	List(context.Context, apix.Call, string, string, int) (map[string]any, error)
	Config(context.Context, apix.Call, string) (map[string]any, error)
	Ack(context.Context, apix.Call, string, string) (bool, error)
}

const inboxRejected apix.Reason = "voice_inbox_rejected"

// AgentRoutes charges the aggregate MCP read bucket after the scope check.
func AgentRoutes(store AgentInbox, keyFor func(context.Context, apix.Call) (string, error), wake InboxWake) apix.Unit {
	policy := apix.Policy{Effect: apix.EffectMutation, Auth: []apix.AuthClass{apix.AuthMCPKey}, Deletion: apix.GateEnforced,
		RateLimit: apix.RateLimit{Name: "mcp:read", Subject: apix.SubjectAppKey, Max: 300, Window: time.Hour, Outage: apix.OutageRefuse}, Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone, Surface: apix.SurfaceMCP, DataDomain: apix.DomainChat}
	route := func(method, suffix string) apix.Route {
		p := policy
		if suffix == "/wait" {
			p.Timeout = apix.TimeoutStream
		}
		return apix.Route{Method: method, Pattern: "/v1/mcp/voice-inbox" + suffix, Policy: p, Handle: func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
			key, err := keyFor(ctx, c)
			if err != nil {
				return apix.Output{}, err
			}
			out := apix.Output{Header: map[string]string{"Cache-Control": "private, no-store"}}
			switch suffix {
			case "/wait":
				out.Body, err = wait(ctx, c, in, key, store, wake)
			case "/config":
				out.Body, err = store.Config(ctx, c, key)
			case "":
				status, limit, invalid := inboxQuery(in)
				if invalid != nil {
					return apix.Output{}, invalid
				}
				out.Body, err = store.List(ctx, c, key, status, limit)
			default:
				return acknowledge(ctx, c, in.Path("message_id"), key, store)
			}
			return out, err
		}}
	}
	return apix.Unit{Name: "agent-inbox", Reasons: []apix.Reason{VoiceStoreUnavailable, inboxRejected}, Routes: []apix.Route{route("GET", ""), route("GET", "/config"), route("GET", "/wait"), route("POST", "/{message_id}/ack")}}
}

func inboxQuery(in apix.Input) (string, int, *apix.Error) {
	status, limit := "pending", 20
	var issues []apix.Issue
	if values := in.Query("status"); len(values) > 0 {
		status = values[len(values)-1]
		if status != "pending" && status != "delivered" && status != "all" {
			const allowed = "'pending', 'delivered' or 'all'"
			issues = append(issues, apix.Issue{Loc: []any{"query", "status"}, Input: status, Type: "literal_error", Msg: "Input should be " + allowed, Context: map[string]any{"expected": allowed}})
		}
	}
	if len(in.Query("limit")) > 0 {
		n, errs := apix.QueryInt(in, "limit")
		limit = max(1, min(50, n))
		issues = append(issues, errs...)
	}
	if len(issues) > 0 {
		return "", 0, apix.Invalid(issues...)
	}
	return status, limit, nil
}

func acknowledge(ctx context.Context, c apix.Call, id, key string, store AgentInbox) (apix.Output, error) {
	found, ackErr := store.Ack(ctx, c, key, id)
	if ackErr != nil {
		return apix.Output{}, ackErr
	}
	if !found {
		return apix.Output{}, &apix.Error{Status: 404, Reason: inboxRejected, Detail: "Voice prompt not found"}
	}
	return apix.Output{Body: map[string]string{"id": id, "delivery_status": "delivered"}}, nil
}
