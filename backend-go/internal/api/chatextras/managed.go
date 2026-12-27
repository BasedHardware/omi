package chatextras

import (
	"bytes"
	"context"
	"errors"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ManagedStore charges the request, then the accepted question, then reported tokens.
type ManagedStore interface {
	Hit(context.Context, apix.Call, string, int) (int64, int64, error)
	Question(context.Context, apix.Call, string, *string, string) error
	Tokens(context.Context, apix.Call, ChatUsage) error
}

// GatewayRequest carries only translated fields, with a separate correlation ID.
type GatewayRequest struct {
	Plan               string
	Body               object
	raw                []byte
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

func (p ManagedChat) prepare(in apix.Input) (GatewayRequest, apix.Output) {
	var r GatewayRequest
	media, _, _ := strings.Cut(in.Header("Content-Type"), ";")
	main, sub, _ := strings.Cut(strings.ToLower(strings.TrimSpace(media)), "/")
	if len(in.Body) > 0 && (main != "application" || (sub != "json" && !strings.HasSuffix(sub, "+json"))) {
		return r, fieldError("", "dict_type", "Input should be a valid dictionary", string(in.Body))
	}
	var raw any
	r.raw = bytes.TrimPrefix(in.Body, []byte{0xef, 0xbb, 0xbf})
	if !decode(r.raw, &raw, false) || raw == nil {
		return r, fieldError("", "missing", "Field required", nil)
	}
	body, ok := raw.(object)
	if !ok {
		return r, fieldError("", "dict_type", "Input should be a valid dictionary", raw)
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
	if invalid := gatewayBody(&r, body, messages, marked); invalid.Status != 0 {
		return r, invalid
	}
	r.Streaming = body["stream"] == true
	if values := in.HeaderValues("X-App-Platform"); len(values) > 0 {
		r.Platform = &values[0]
	}
	return r, apix.Output{}
}

func allowSearch(messages []any) bool {
	if len(messages) == 0 || privateOutput(messages) {
		return false
	}
	return !prohibits(instruction(flat(asObject(messages[len(messages)-1])["content"])))
}

func (p ManagedChat) admit(ctx context.Context, c apix.Call, r *GatewayRequest) apix.Output {
	name := ""
	if r.Platform != nil {
		name = *r.Platform
	}
	surface := "chat_agent"
	if r.Feature == "web_search" {
		surface = r.Feature
	}
	budget, o := (Ports{Billing: p.Billing}).budget(ctx, c, surface, name)
	if budget.Denial == "authorization_unavailable" {
		return detail(503, "Service temporarily unavailable. Please try again.")
	}
	if budget.Denial == "invalid_counter" {
		return detail(400, "Invalid request parameters.")
	}
	if o.Status != 0 {
		return o
	}
	r.Plan = budget.UsagePlan
	if r.Feature == "web_search" {
		if budget.WebEnabled {
			r.Body["model"] = searchLane
			delete(r.Body, "tools")
			delete(r.Body, "tool_choice")
			messages, ok := r.Body["messages"].([]object)
			if !ok {
				return detail(400, "Invalid request parameters.")
			}
			r.Body["messages"] = searchMessages(messages)
		} else {
			r.Feature = "chat_agent"
		}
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
	r, invalid := p.prepare(in)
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
	if denied := p.admit(ctx, c, &r); denied.Status != 0 {
		return denied, nil
	}
	headers := map[string]string{contractHeader: "1", "X-Request-Id": r.RequestID}
	if r.Streaming {
		headers["Content-Type"] = "text/event-stream; charset=utf-8"
		headers["Cache-Control"] = "no-cache"
		serve := p.stream(r, execution)
		return apix.Output{Header: headers, StreamWithCall: serve}, nil
	}
	ctx, c, cancel := apix.ProviderCall(ctx, c)
	defer cancel()
	var response object
	accepted := func(live apix.Call) error { return p.Store.Question(ctx, live, execution, r.Platform, r.Plan) }
	receive := func(live apix.Call, raw []byte) error {
		if !decode(raw, &response, false) || response == nil {
			return errReply
		}
		return p.account(ctx, live, r.Plan, asObject(response["usage"]))
	}
	if err = p.Gateway.Run(ctx, c, r, accepted, receive); err != nil {
		if errors.Is(err, ErrCircuitOpen) {
			return detail(503, "Upstream provider unavailable"), nil
		}
		return detail(502, "Upstream provider error"), nil
	}
	body := object{}
	for _, field := range []string{"id", "object", "created", "model", "choices", "usage", "system_fingerprint", "service_tier", "citations", "search_results", "error"} {
		if v, ok := response[field]; ok {
			body[field] = v
		}
	}
	return apix.Output{Header: headers, Body: body}, nil
}

func unavailable() (apix.Output, error) {
	return detail(503, "Service temporarily unavailable. Please try again."), nil
}

func gatewayBody(r *GatewayRequest, body object, messages []any, marked bool) apix.Output {
	lane, thinking := managedLane(body)
	if lane == "" {
		return detail(400, "unsupported model")
	}
	var ok bool
	search := lane == agentLane && !thinking && searchRequested(body, messages) && allowSearch(messages)
	r.Body, ok = translate(body, lane, thinking, marked)
	if !ok {
		return detail(400, "Invalid request parameters.")
	}
	if search {
		lane = searchLane
	}
	r.Feature = strings.ReplaceAll(strings.TrimPrefix(lane, "omi:auto:"), "-", "_")
	return apix.Output{}
}
