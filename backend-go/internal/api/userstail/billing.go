package userstail

import (
	"context"
	"encoding/json"
	"math"
	"regexp"
	"slices"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Client carries the plan and storefront hints used by the billing authority.
type Client struct{ Platform, Build, Version, Identity, Region string }

// Billing resolves fresh billing authority, including Stripe, and held-content admission.
type Billing interface {
	Subscription(context.Context, apix.Call, Client) (Subscription, error)
	Quota(context.Context, apix.Call, string) (Quota, error)
	Admitted(context.Context, apix.Call) (bool, error)
	Allowance(context.Context, apix.Call, string) (managed bool, reason string, err error)
}

// Quota is the customer project's desktop chat snapshot.
type Quota struct {
	Plan    string   `json:"plan"`
	Type    string   `json:"plan_type"`
	Unit    string   `json:"unit"`
	Used    float64  `json:"used"`
	Limit   *float64 `json:"limit"`
	Percent float64  `json:"percent"`
	Allowed bool     `json:"allowed"`
	Reset   *int64   `json:"reset_at"`
	Overage bool     `json:"is_overage_plan"`
	Cap     any      `json:"chat_at_cap,omitempty"`
	Shared  bool     `json:"uses_shared_budget,omitempty"`
}

func (p Ports) quota(ctx context.Context, c call, in input) (output, error) {
	q, err := p.Billing.Quota(ctx, c, in.Header("X-App-Platform"))
	q.Percent = 0
	if q.Limit != nil && *q.Limit > 0 {
		q.Percent = min(100, math.RoundToEven(10000*q.Used / *q.Limit)/100)
	}
	q.Used = math.RoundToEven(q.Used*10000) / 10000
	return output{Body: q}, err
}

// AudioSubscription resolves the owner-scoped subscription read.
type AudioSubscription interface {
	Subscription(context.Context, apix.Call, Client) (Subscription, error)
}

// ProcessingChoice admits a single explicit backlog request.
type ProcessingChoice interface {
	Process(context.Context, apix.Call, string) (*Backlog, error)
}

type audioRoutes struct {
	AudioSubscription
	ProcessingChoice
}

func (p audioRoutes) subscription(ctx context.Context, c call, in input) (output, error) {
	v, err := p.Subscription(ctx, c, Client{in.Header("X-App-Platform"), in.Header("X-App-Build"), in.Header("X-App-Version"), in.Header("X-Omi-Plan-Identity"), in.Header("X-Omi-Storefront-Region")})
	if err != nil {
		return output{}, err
	}
	v.project()
	return output{Body: v}, nil
}

func (p audioRoutes) process(ctx context.Context, c call, in input) (output, error) {
	k := in.Header("Idempotency-Key")
	if n := utf8.RuneCountInString(k); n < 8 || n > 128 {
		return output{}, invalid("header", "Idempotency-Key")
	}
	v, err := p.Process(ctx, c, k)
	if err != nil {
		return output{}, err
	}
	if v == nil {
		return output{}, Refuse(404, "Not found")
	}
	if v.State == "capped" {
		return output{}, Refuse(402, object{"error": "usage_budget_exhausted", "trigger": "usage_budget"})
	}
	return output{Body: v}, nil
}

func (p Ports) activate(ctx context.Context, c call, in input) (output, error) {
	var req struct {
		Fingerprints map[string]*string `json:"fingerprints"`
	}
	if json.Unmarshal(in.Body, &req) != nil || req.Fingerprints == nil {
		return output{}, invalid("body", "fingerprints")
	}
	if len(req.Fingerprints) == 0 || len(req.Fingerprints) == 1 && req.Fingerprints["deepgram"] != nil {
		return output{}, Refuse(400, "At least one LLM provider fingerprint is required")
	}
	out := map[string]string{}
	pattern := regexp.MustCompile("^[a-f0-9]{64}$")
	for provider, fp := range req.Fingerprints {
		if fp == nil {
			return output{}, invalid("body", "fingerprints")
		}
		if !slices.Contains([]string{"openai", "anthropic", "gemini", "openrouter", "deepgram"}, provider) {
			return output{}, Refuse(400, "Unknown provider: "+provider)
		}
		if !pattern.MatchString(*fp) {
			return output{}, Refuse(400, "Invalid fingerprint for "+provider+": expected lowercase hex SHA-256 (64 chars)")
		}
		out[provider] = *fp
	}
	return output{Body: object{"active": true}}, p.Profiles.Keys(ctx, c, out)
}

func (p Ports) deactivate(ctx context.Context, c call, _ input) (output, error) {
	return output{Body: object{"active": false}}, p.Profiles.Keys(ctx, c, nil)
}

// Choice is the complete immutable monthly decision.
type Choice struct {
	Period  string `json:"period" firestore:"period"`
	Value   string `json:"choice" firestore:"choice"`
	DontAsk bool   `json:"dont_ask_again" firestore:"dont_ask_again"`
}

func (p Ports) admit(ctx context.Context, c call, in input) (string, error) {
	denied := Refuse(404, "held_content_unavailable")
	if in.Header("X-Omi-Held-Content") != "1" {
		return "", denied
	}
	allowed, err := p.Billing.Admitted(ctx, c)
	if err != nil {
		return "", err
	}
	if !allowed {
		return "", denied
	}
	return p.Clock.Now().UTC().Format("2006-01"), nil
}

func exhausted(reason string) bool {
	return reason == "plan_allowance_exhausted" || reason == "usage_budget_exhausted"
}

func (p Ports) choice(ctx context.Context, c call, in input) (output, error) {
	period, err := p.admit(ctx, c, in)
	if err != nil {
		return output{}, err
	}
	managed, reason, err := p.Billing.Allowance(ctx, c, in.Header("X-App-Platform"))
	if err != nil {
		return output{}, err
	}
	v, err := p.Data.Choice(ctx, c, period, nil)
	state := "held_pending_choice"
	switch {
	case managed:
		state = "managed"
	case !exhausted(reason):
		state = "unavailable"
	case v != nil && v.Value == "on_device":
		state = "on_device"
	}
	return output{Body: object{"period": period, "state": state, "choice": v, "ask": exhausted(reason) && v == nil}}, err
}

func strict(body []byte, dst any) bool {
	d := json.NewDecoder(strings.NewReader(string(body)))
	d.DisallowUnknownFields()
	return json.Valid(body) && d.Decode(dst) == nil
}

func (p Ports) putChoice(ctx context.Context, c call, in input) (output, error) {
	period, err := p.admit(ctx, c, in)
	if err != nil {
		return output{}, err
	}
	var v Choice
	var fields map[string]json.RawMessage
	if !strict(in.Body, &v) || json.Unmarshal(in.Body, &fields) != nil || fields["period"] == nil || string(fields["period"]) == "null" || string(fields["dont_ask_again"]) == "null" || (v.Value != "on_device" && v.Value != "upgrade") {
		return output{}, invalid("body", "choice")
	}
	if v.Period != period {
		return output{}, Refuse(409, "budget_period_changed")
	}
	_, reason, err := p.Billing.Allowance(ctx, c, in.Header("X-App-Platform"))
	if err != nil {
		return output{}, err
	}
	if !exhausted(reason) {
		return output{}, Refuse(409, "budget_not_exhausted")
	}
	saved, err := p.Data.Choice(ctx, c, period, &v)
	return output{Body: object{"period": period, "choice": saved, "ask": false}}, err
}

// Usage is accounting only. No model is invoked.
type Usage struct {
	Input   int64    `json:"input_tokens"`
	Output  int64    `json:"output_tokens"`
	Read    int64    `json:"cache_read_tokens"`
	Write   int64    `json:"cache_write_tokens"`
	Total   int64    `json:"total_tokens"`
	Cost    *float64 `json:"cost_usd"`
	Account string   `json:"account"`
}

func (p Ports) usage(ctx context.Context, c call, in input) (output, error) {
	v := Usage{Account: "omi"}
	var raw object
	if json.Unmarshal(in.Body, &raw) != nil || raw == nil || json.Unmarshal(in.Body, &v) != nil || min(v.Input, v.Output, v.Read, v.Write, v.Total) < 0 || v.Cost != nil && *v.Cost < 0 || utf8.RuneCountInString(v.Account) > 100 {
		return output{}, invalid("body", "usage")
	}
	for _, k := range []string{"account", "input_tokens", "output_tokens", "total_tokens", "cache_read_tokens", "cache_write_tokens"} {
		if item, ok := raw[k]; ok && item == nil {
			return output{}, invalid("body", k)
		}
	}
	return output{Body: object{"status": "ok"}}, p.Data.Usage(ctx, c, v)
}

func (p Ports) surface(ctx context.Context, c call, in input) (output, error) {
	var v struct {
		Session    string `json:"session_id"`
		Open       *bool  `json:"surface_open"`
		Foreground *bool  `json:"foreground"`
		Visible    *bool  `json:"transcript_visible"`
	}
	if !strict(in.Body, &v) || v.Open == nil || v.Foreground == nil || v.Visible == nil {
		return output{}, invalid("body", "surface_open")
	}
	if valid, matchErr := regexp.MatchString("^[a-zA-Z0-9-]{1,64}$", v.Session); matchErr != nil || !valid {
		return output{}, invalid("body", "session_id")
	}
	first, err := p.Profiles.Surface(ctx, c, v.Session, *v.Open)
	if err != nil {
		return output{}, err
	}
	if first {
		err = p.Tasks.Promote(ctx, c)
	}
	return output{Body: object{"status": "ok"}}, err
}
