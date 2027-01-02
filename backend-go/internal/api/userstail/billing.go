package userstail

import (
	"context"
	"encoding/json"
	"errors"
	"regexp"
	"slices"
	"strconv"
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
	BudgetAuthority
}

// BudgetAuthority resolves the server cohort and current transcription allowance.
type BudgetAuthority interface {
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
	return quotaHandler(p.Billing)(ctx, c, in)
}

// QuotaReader reads the customer project's desktop chat snapshot, unrounded.
type QuotaReader interface {
	Quota(context.Context, apix.Call, string) (Quota, error)
}

// quotaWire is ChatUsageQuota as FastAPI serializes it: whole floats keep ".0", and
// chat_at_cap and uses_shared_budget are omitted when inactive.
type quotaWire struct {
	Plan    string      `json:"plan"`
	Type    string      `json:"plan_type"`
	Unit    string      `json:"unit"`
	Used    apix.Float  `json:"used"`
	Limit   *apix.Float `json:"limit"`
	Percent apix.Float  `json:"percent"`
	Allowed bool        `json:"allowed"`
	Reset   *int64      `json:"reset_at"`
	Overage bool        `json:"is_overage_plan"`
	Cap     any         `json:"chat_at_cap,omitempty"`
	Shared  bool        `json:"uses_shared_budget,omitempty"`
}

// quotaHandler rounds as routers/users.py get_user_chat_usage_quota does: percent
// from the unrounded use, capped at 100, then the use to four places.
func quotaHandler(q QuotaReader) apix.HandlerFunc {
	return func(ctx context.Context, c call, in input) (output, error) {
		v, err := q.Quota(ctx, c, in.Header("X-App-Platform"))
		var refusal *apix.Error
		switch {
		case err == nil:
		case errors.As(err, &refusal), errors.Is(err, context.Canceled), errors.Is(err, context.DeadlineExceeded):
			return output{}, err
		default:
			// Python has no handler for a malformed row or a failed read: Starlette's plain 500.
			return output{}, &apix.Error{Status: 500, Reason: "tail_refusal", Raw: []byte("Internal Server Error"),
				Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
		}
		w := quotaWire{Plan: v.Plan, Type: v.Type, Unit: v.Unit, Used: apix.Float(pyRound(v.Used, 4)), Allowed: v.Allowed,
			Reset: v.Reset, Overage: v.Overage, Cap: v.Cap, Shared: v.Shared}
		if v.Limit != nil {
			limit := apix.Float(*v.Limit)
			w.Limit = &limit
			if *v.Limit > 0 {
				w.Percent = apix.Float(min(100, pyRound(100*v.Used / *v.Limit, 2)))
			}
		}
		return output{Body: w}, nil
	}
}

// pyRound is Python's round(x, places): the correctly rounded decimal, ties to even.
func pyRound(x float64, places int) float64 {
	r, err := strconv.ParseFloat(strconv.FormatFloat(x, 'f', places, 64), 64)
	if err != nil {
		return x
	}
	return r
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
	allowed, err := p.Budget.Admitted(ctx, c)
	if err != nil {
		return "", err
	}
	if !allowed {
		return "", denied
	}
	return p.Clock.Now().UTC().Format("2006-01"), nil
}

func exhausted(reason string) bool {
	return reason == "plan_allowance_exhausted"
}

func (p Ports) choice(ctx context.Context, c call, in input) (output, error) {
	period, err := p.admit(ctx, c, in)
	if err != nil {
		return output{}, err
	}
	managed, reason, err := p.Budget.Allowance(ctx, c, in.Header("X-App-Platform"))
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
	v, bad := decodeChoice(in.Body)
	if bad != nil {
		return output{}, bad
	}
	if v.Period != period {
		return output{}, Refuse(409, "budget_period_changed")
	}
	_, reason, err := p.Budget.Allowance(ctx, c, in.Header("X-App-Platform"))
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

func decodeChoice(body []byte) (Choice, *apix.Error) {
	var raw any
	if len(body) > 0 && json.Unmarshal(body, &raw) != nil {
		return Choice{}, apix.BadJSON(0)
	}
	fields, ok := raw.(object)
	if !ok {
		issue := apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required", Input: raw}
		if raw != nil {
			issue.Type = "model_attributes_type"
			issue.Msg = "Input should be a valid dictionary or object to extract fields from"
		}
		return Choice{}, apix.Invalid(issue)
	}
	var issues []apix.Issue
	add := func(k, kind, msg string, v any) {
		issues = append(issues, apix.Issue{Type: kind, Loc: []any{"body", k}, Msg: msg, Input: v})
	}
	period, isString := fields["period"].(string)
	if _, found := fields["period"]; !found {
		add("period", "missing", "Field required", fields)
	} else if !isString {
		add("period", "string_type", "Input should be a valid string", fields["period"])
	}
	choice, valid := fields["choice"].(string)
	if _, found := fields["choice"]; !found {
		add("choice", "missing", "Field required", fields)
	} else if !valid || choice != "on_device" && choice != "upgrade" {
		const expected = "'on_device' or 'upgrade'"
		add("choice", "literal_error", "Input should be "+expected, fields["choice"])
		issues[len(issues)-1].Context = object{"expected": expected}
	}
	dontAsk, isBool := fields["dont_ask_again"].(bool)
	if _, found := fields["dont_ask_again"]; found && !isBool {
		add("dont_ask_again", "bool_type", "Input should be a valid boolean", fields["dont_ask_again"])
	}
	for k, v := range fields {
		if k != "period" && k != "choice" && k != "dont_ask_again" {
			add(k, "extra_forbidden", "Extra inputs are not permitted", v)
		}
	}
	if len(issues) > 0 {
		return Choice{}, apix.Invalid(issues...)
	}
	return Choice{Period: period, Value: choice, DontAsk: dontAsk}, nil
}
