// Package entitlements serves the read-only billing and usage routes.
package entitlements

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Tokens counts usage across all models for a feature.
type Tokens struct {
	Input  int64 `json:"input_tokens"`
	Output int64 `json:"output_tokens"`
	Calls  int64 `json:"call_count"`
}

// Feature is one entry in the usage ranking.
type Feature struct {
	Name string `json:"feature"`
	Tokens
	Total int64 `json:"total_tokens"`
}

// Summary retains feature totals and their first-seen order.
type Summary struct {
	Tokens map[string]Tokens
	Order  []string
}

func (s Summary) top(limit int) []Feature {
	features := make([]Feature, 0, len(s.Order))
	for _, name := range s.Order {
		tokens := s.Tokens[name]
		features = append(features, Feature{Name: name, Tokens: tokens, Total: tokens.Input + tokens.Output})
	}
	slices.SortStableFunc(features, func(a, b Feature) int {
		switch {
		case a.Total > b.Total:
			return -1
		case a.Total < b.Total:
			return 1
		default:
			return 0
		}
	})
	return features[:min(limit, len(features))]
}

// Stats holds the counters exposed by the hourly usage API.
type Stats struct {
	Transcription int64 `json:"transcription_seconds"`
	Words         int64 `json:"words_transcribed"`
	Insights      int64 `json:"insights_gained"`
	Memories      int64 `json:"memories_created"`
	Speech        int64 `json:"speech_seconds"`
}

// Point is one time bucket in the usage history.
type Point struct {
	Date string `json:"date"`
	Stats
}

// Usage holds the selected period and its history.
type Usage struct {
	Today   *Stats  `json:"today"`
	Monthly *Stats  `json:"monthly"`
	Yearly  *Stats  `json:"yearly"`
	AllTime *Stats  `json:"all_time"`
	History []Point `json:"history"`
}

// Store reads usage within the authenticated owner’s scope.
type Store interface {
	Summary(context.Context, apix.Call, string) (Summary, error)
	Total(context.Context, apix.Call) (float64, error)
	Usage(context.Context, apix.Call, string, string, time.Time) (Usage, error)
}

// Ports supplies the usage reader and clock.
type Ports struct {
	Store Store
	Clock clock.Clock
}

// ReasonUsageUnavailable reports a usage read or decoding failure.
const ReasonUsageUnavailable apix.Reason = "entitlements_usage_unavailable"

// Reasons lists the outcomes emitted by the entitlements unit.
func Reasons() []apix.Reason { return []apix.Reason{ReasonUsageUnavailable} }

// Unit mounts the six Slice 1 routes.
func Unit(p Ports) apix.Unit {
	get := apix.Policy{
		Effect: apix.EffectPureRead,
		Auth:   []apix.AuthClass{apix.AuthFirebaseUser}, Deletion: apix.GateEnforced,
		RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone,
		Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainBilling,
	}
	return apix.Unit{Name: "entitlements", Reasons: Reasons(), Routes: []apix.Route{
		{Method: "GET", Pattern: "/v1/users/me/paywall", Policy: get, Handle: apix.Typed(nothing, paywall, jsonOutput)},
		{Method: "GET", Pattern: "/v1/users/me/trial", Policy: get, Handle: apix.Typed(nothing, trial, jsonOutput)},
		{Method: "GET", Pattern: "/v1/users/me/llm-usage", Policy: get, Handle: apix.Typed(decodeSummary, p.llm, jsonOutput)},
		{Method: "GET", Pattern: "/v1/users/me/llm-usage/top-features", Policy: get, Handle: apix.Typed(decodeTop, p.llm, jsonOutput)},
		{Method: "GET", Pattern: "/v1/users/me/llm-usage/total", Policy: get, Handle: apix.Typed(nothing, p.total, jsonOutput)},
		{Method: "GET", Pattern: "/v1/users/me/usage", Policy: get, Handle: apix.Typed(decodeUsage, p.usage, jsonOutput)},
	}}
}

func nothing(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }

func jsonOutput(value any) apix.Output { return apix.Output{Body: value} }

func paywall(context.Context, apix.Call, struct{}) (any, error) {
	return map[string]bool{"paywalled": false}, nil
}

func trial(context.Context, apix.Call, struct{}) (any, error) {
	return map[string]any{
		"trial_started_at": nil, "trial_ends_at": nil, "trial_remaining_seconds": 0,
		"trial_expired": false, "trial_duration_seconds": 259200, "plan_after_trial": rules.BasicDisplayName,
		"trial_features": []string{"unlimited_listening", "unlimited_transcription", "unlimited_memories",
			"unlimited_insights", fmt.Sprintf("%d_chat_questions_per_month", rules.BasicChatQuestions)},
	}, nil
}

type llmQuery struct {
	days, limit int
	onlyTop     bool
}

func decodeSummary(in apix.Input) (llmQuery, *apix.Error) {
	var issues []queryIssue
	days := queryInt(in, "days", 30, 1, 365, &issues)
	return llmQuery{days: days, limit: 5}, validation(issues)
}

func decodeTop(in apix.Input) (llmQuery, *apix.Error) {
	var issues []queryIssue
	days := queryInt(in, "days", 30, 1, 365, &issues)
	limit := queryInt(in, "limit", 3, 1, 10, &issues)
	return llmQuery{days: days, limit: limit, onlyTop: true}, validation(issues)
}

func queryInt(in apix.Input, field string, fallback, lower, upper int, issues *[]queryIssue) int {
	values := in.Query(field)
	if len(values) == 0 {
		return fallback
	}
	raw := values[len(values)-1]
	value := strings.TrimSpace(raw)
	if whole, fraction, decimal := strings.Cut(value, "."); decimal && fraction != "" && strings.Trim(fraction, "0") == "" {
		value = whole
	}
	// Pydantic allows a single underscore between decimal digits. Keep
	// overflow distinct from syntax errors for the bounded query fields.
	digits := strings.TrimLeft(value, "+-")
	if strings.Contains(value, "_") && !strings.HasPrefix(digits, "_") &&
		!strings.HasSuffix(digits, "_") && !strings.Contains(digits, "__") {
		value = strings.ReplaceAll(value, "_", "")
		digits = strings.TrimLeft(value, "+-")
	}
	n, err := strconv.Atoi(value)
	issue := queryIssue{Loc: []string{"query", field}, Input: raw}
	switch {
	case len(digits) > 4300 && strings.Trim(digits, "0123456789") == "":
		issue.Type, issue.Msg = "int_parsing_size", "Unable to parse input string as an integer, exceeded maximum size"
	case err != nil && (strings.Trim(digits, "0123456789") != "" || !errors.Is(err, strconv.ErrRange)):
		issue.Type, issue.Msg = "int_parsing", "Input should be a valid integer, unable to parse string as an integer"
	case n < lower:
		issue.Type, issue.Msg = "greater_than_equal", fmt.Sprintf("Input should be greater than or equal to %d", lower)
		issue.Context = map[string]any{"ge": lower}
	case n > upper:
		issue.Type, issue.Msg = "less_than_equal", fmt.Sprintf("Input should be less than or equal to %d", upper)
		issue.Context = map[string]any{"le": upper}
	default:
		return n
	}
	*issues = append(*issues, issue)
	return 0
}

type queryIssue struct {
	Type    string         `json:"type"`
	Loc     []string       `json:"loc"`
	Msg     string         `json:"msg"`
	Input   string         `json:"input"`
	Context map[string]any `json:"ctx,omitempty"`
}

func validation(issues []queryIssue) *apix.Error {
	if len(issues) > 0 {
		return &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: issues}
	}
	return nil
}

func (p Ports) llm(ctx context.Context, call apix.Call, q llmQuery) (any, error) {
	cutoff := p.Clock.Now().UTC().AddDate(0, 0, -q.days).Format(time.DateOnly)
	summary, err := p.Store.Summary(ctx, call, cutoff)
	if err != nil {
		return nil, err
	}
	top := summary.top(q.limit)
	if q.onlyTop {
		return top, nil
	}
	return map[string]any{"summary": summary.Tokens, "top_features": top, "period_days": q.days}, nil
}

func (p Ports) total(ctx context.Context, call apix.Call, _ struct{}) (any, error) {
	value, err := p.Store.Total(ctx, call)
	return map[string]float64{"total_cost_usd": value}, err
}

type usageQuery struct{ period, zone string }

func decodeUsage(in apix.Input) (usageQuery, *apix.Error) {
	query := usageQuery{period: "today"}
	if values := in.Query("time_zone"); len(values) > 0 {
		query.zone = values[len(values)-1]
	}
	if values := in.Query("period"); len(values) > 0 {
		query.period = values[len(values)-1]
	}
	switch query.period {
	case "today", "monthly", "yearly", "all_time":
		return query, nil
	default:
		const expected = "'today', 'monthly', 'yearly' or 'all_time'"
		return query, validation([]queryIssue{{Type: "enum", Loc: []string{"query", "period"}, Input: query.period,
			Msg: "Input should be " + expected, Context: map[string]any{"expected": expected}}})
	}
}

func (p Ports) usage(ctx context.Context, call apix.Call, q usageQuery) (any, error) {
	return p.Store.Usage(ctx, call, q.period, q.zone, p.Clock.Now())
}
