package chatextras

import (
	"context"
	"errors"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// ManagedStore charges the request, then the accepted question, then reported tokens.
type ManagedStore interface {
	Hit(context.Context, apix.Call, string, int) (int64, int64, error)
	WebEnabled(context.Context, apix.Call) bool
	Question(context.Context, apix.Call, string, *string) error
	Tokens(context.Context, apix.Call, ChatUsage) error
}

// GatewayRequest carries only translated fields, with a separate correlation ID.
type GatewayRequest struct {
	Body               object
	Feature, RequestID string
	Platform           *string
	Streaming          bool
}

// Gateway notifies acceptance before forwarding the first response bytes.
type Gateway interface {
	Run(context.Context, apix.Call, GatewayRequest, func(apix.Call) error, func(apix.Call, []byte) error) error
}

// ErrCircuitOpen indicates a local refusal before contacting the gateway.
var ErrCircuitOpen = errors.New("gateway circuit open")

// ManagedChat serves the managed desktop chat contract.
type ManagedChat struct {
	Clock   clock.Clock
	Direct  bool
	Store   ManagedStore
	Billing Billing
	Gateway Gateway
	NewID   func() (string, error)
	BYOK    []string
}

const contractHeader = "X-Omi-Chat-Contract-Version"

// Unit registers the managed completion endpoint.
func (p ManagedChat) Unit() apix.Unit {
	headers := append([]string{"Content-Type", contractHeader, "X-Omi-Request-Id", "X-App-Platform"}, p.BYOK...)
	policy := apix.Policy{Headers: headers, Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, AuthActivity: apix.AuthWithActivityHooks, Deletion: apix.GateEnforced, Effect: apix.EffectMutation, DataDomain: apix.DomainChat, Surface: apix.SurfaceFirstPartyApp, Timeout: apix.TimeoutDefault, RateLimit: apix.NoRateLimit(), JSONBody: true, MaxBodyBytes: 16 << 20}
	return apix.Unit{Name: "desktop-chat", Reasons: Reasons(), Routes: []apix.Route{{Method: "POST", Pattern: "/v2/chat/completions", Policy: policy, Handle: p.complete}}}
}

func (p ManagedChat) prepare(ctx context.Context, c apix.Call, in apix.Input) (GatewayRequest, apix.Output) {
	var r GatewayRequest
	var raw any
	if !decode(in.Body, &raw, false) || raw == nil {
		return r, fieldError("missing", "Field required", nil)
	}
	body, ok := raw.(object)
	if !ok {
		return r, fieldError("dict_type", "Input should be a valid dictionary", raw)
	}
	if v := in.HeaderValues(contractHeader); len(v) > 0 && v[0] != "1" {
		return r, detail(426, "Unsupported chat contract version")
	}
	for _, k := range p.BYOK {
		if in.Header(k) != "" {
			return r, detail(503, "BYOK requests are served by the Python backend")
		}
	}
	messages := list(body["messages"])
	marked := cleanMessages(messages)
	if p.Direct {
		search := searchRequested(body, messages) && p.allowSearch(ctx, c, messages)
		payload, problem := directBody(body, search)
		if problem != "" {
			return r, detail(400, problem)
		}
		r.Body = payload
	} else {
		if invalid := p.gatewayBody(ctx, c, &r, body, messages, marked); invalid.Status != 0 {
			return r, invalid
		}
	}
	r.Streaming = body["stream"] == true
	if values := in.HeaderValues("X-App-Platform"); len(values) > 0 {
		r.Platform = &values[0]
	}
	return r, apix.Output{}
}

func (p ManagedChat) allowSearch(ctx context.Context, c apix.Call, messages []any) bool {
	if !p.Store.WebEnabled(ctx, c) || privateOutput(messages) {
		return false
	}
	return !prohibits(instruction(flat(asObject(messages[len(messages)-1])["content"])))
}

func (p ManagedChat) admit(ctx context.Context, c apix.Call, platform *string) apix.Output {
	name := ""
	if platform != nil {
		name = *platform
	}
	if o := (Ports{Billing: p.Billing}).budget(ctx, c, "chat_agent", name); o.Status != 0 {
		return o
	}
	count, ttl, err := p.Store.Hit(ctx, c, "desktop_chat", 60)
	if err != nil {
		return detail(503, "Chat metering is temporarily unavailable")
	}
	if count > 120 {
		out := detail(429, object{"error": object{"message": "Rate limit exceeded", "type": "rate_limit_error", "code": 429}})
		out.Header = map[string]string{"Retry-After": strconv.FormatInt(max(ttl, 0), 10)}
		return out
	}
	return apix.Output{}
}

func (p ManagedChat) complete(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	if p.Gateway == nil {
		return unavailable()
	}
	r, invalid := p.prepare(ctx, c, in)
	if invalid.Status != 0 {
		return invalid, nil
	}
	execution, err := p.NewID()
	if err != nil {
		return unavailable()
	}
	r.RequestID = in.Header("X-Omi-Request-Id")
	if r.RequestID == "" {
		r.RequestID = execution
	}
	if denied := p.admit(ctx, c, r.Platform); denied.Status != 0 {
		return denied, nil
	}
	headers := map[string]string{contractHeader: "1", "X-Request-Id": r.RequestID}
	if r.Streaming {
		headers["Content-Type"] = "text/event-stream; charset=utf-8"
		headers["Cache-Control"] = "no-cache"
		serve := p.stream(r, execution)
		if p.Direct {
			serve = p.streamDirect(r, execution)
		}
		return apix.Output{Header: headers, StreamWithCall: serve}, nil
	}
	if p.Direct {
		return p.directReply(ctx, c, r, execution, headers)
	}
	var response object
	accepted := func(live apix.Call) error { return p.Store.Question(ctx, live, execution, r.Platform) }
	receive := func(live apix.Call, raw []byte) error {
		if !decode(raw, &response, false) || response == nil {
			return errReply
		}
		return p.account(ctx, live, asObject(response["usage"]))
	}
	if err = p.Gateway.Run(ctx, c, r, accepted, receive); err != nil {
		if errors.Is(err, ErrCircuitOpen) {
			return detail(503, "Upstream provider unavailable"), nil
		}
		return detail(502, "Upstream provider error"), nil
	}
	return apix.Output{Header: headers, Body: response}, nil
}

func unavailable() (apix.Output, error) {
	return detail(503, "Service temporarily unavailable. Please try again."), nil
}

func (p ManagedChat) gatewayBody(ctx context.Context, c apix.Call, r *GatewayRequest, body object, messages []any, marked bool) apix.Output {
	lane, thinking := managedLane(body)
	if lane == "" {
		return detail(400, "unsupported model")
	}
	var ok bool
	if lane == agentLane && !thinking && searchRequested(body, messages) && p.allowSearch(ctx, c, messages) {
		lane = searchLane
	}
	r.Body, ok = translate(body, lane, thinking, marked)
	if !ok {
		return detail(400, "Invalid request parameters.")
	}
	r.Feature = strings.ReplaceAll(strings.TrimPrefix(lane, "omi:auto:"), "-", "_")
	return apix.Output{}
}
