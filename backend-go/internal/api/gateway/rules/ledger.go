package rules

import (
	"maps"
	"strconv"
	"strings"
	"time"
)

// Outcome is how one provider attempt ended.
type Outcome string

// The outcomes. The values are ledger text shared with Python.
const (
	OutcomeSuccess   Outcome = "success"
	OutcomeError     Outcome = "error"
	OutcomeCancelled Outcome = "cancelled"
)

// CostStatus says what the stored cost of an attempt means.
type CostStatus string

// The cost statuses.
const (
	CostEstimated     CostStatus = "estimated"
	CostUnpriced      CostStatus = "unpriced"
	CostIndeterminate CostStatus = "indeterminate"
	CostNotOmi        CostStatus = "not_omi_cost"
)

// Payer is who the provider bills for an attempt.
type Payer string

// The payers.
const (
	PayerOmi  Payer = "omi"
	PayerBYOK Payer = "byok"
)

// Attempt is one provider call as the executor saw it.
type Attempt struct {
	CacheablePrefixTokens int64
	// Ordinal counts attempts within one invocation, from 1. With the invocation id it is
	// the ledger document's id, so writing an attempt twice creates one document.
	Ordinal         int
	Provider        string
	ConfiguredModel string
	RouteArtifactID string
	FallbackReason  string
	RetryOrdinal    int
	Outcome         Outcome
	// ErrorClass is "none" for a success, else a closed class name.
	ErrorClass string
	Receipt    Receipt
	Status     UsageStatus
	LaneID     string
	// CacheMode is "implicit", "explicit" or "none"; empty is stored as "none".
	CacheMode string
}

// NewAttempt fills the usage status the way the trace does: an explicit status wins (a
// failed or cancelled attempt is indeterminate whatever it reported), else reported usage is
// confirmed when complete and indeterminate when not, and usage that was not reported is not
// reported.
func NewAttempt(a Attempt, explicit UsageStatus) Attempt {
	switch {
	case explicit != "":
		a.Status = explicit
	case a.Receipt.HasUsage && a.Receipt.Complete:
		a.Status = UsageConfirmed
	case a.Receipt.HasUsage:
		a.Status = UsageIndeterminate
	default:
		a.Status = UsageNotReported
	}
	if a.LaneID == "" {
		a.LaneID = "unknown"
	}
	if a.CacheMode == "" {
		a.CacheMode = "none"
	}
	return a
}

// Priced is the policy plane's cost verdict for one attempt.
type Priced struct {
	Status CostStatus
	// MicroUSD and SavingsMicroUSD are stored null unless their Has flag is set.
	MicroUSD        int64
	HasCost         bool
	SavingsMicroUSD int64
	HasSavings      bool
	RateCardID      string
	Basis           string
}

// Invocation is the part of a ledger record shared by every attempt of one request.
type Invocation struct {
	ID          string
	RequestID   string
	Caller      Caller
	Feature     string
	APISurface  string
	Payer       Payer
	Scope       string
	Environment string
	OccurredAt  time.Time
}

// AttemptID is the ledger document id of an attempt.
func AttemptID(invocation string, ordinal int) string {
	return invocation + ":" + strconv.Itoa(ordinal)
}

// Subscription is what the owner's user document says about their plan.
type Subscription struct {
	// UserExists is whether users/{uid} exists; HasPlan whether subscription.plan is a
	// non-blank string.
	UserExists bool
	HasPlan    bool
	Plan       string
}

// Plans is the plan catalog the ledger attributes to.
type Plans struct {
	Known   []string
	Aliases map[string]string
}

// Tier is the subscription tier written on an attempt. An attempt with no owner is
// unattributed; an owner with no plan on record is on the basic plan.
func Tier(uid string, sub Subscription) string {
	if uid == "" {
		return "unattributed"
	}
	if !sub.UserExists || !sub.HasPlan {
		return "basic"
	}
	if plan := PyStrip(sub.Plan); plan != "free" {
		return plan
	}
	return "basic"
}

// PlanID is the catalog plan an attempt's cost is attributed to. A missing or unknown plan
// is reported as missing, never assumed to be the free plan: that would move paid cost into
// the free plan and make the report look complete.
func PlanID(uid string, sub Subscription, plans Plans) (string, bool) {
	if uid == "" || !sub.UserExists || !sub.HasPlan {
		return "", false
	}
	plan := PyStrip(sub.Plan)
	if plan == "free" {
		plan = "basic"
	}
	if contains(plans.Known, plan) {
		return plan, true
	}
	alias, ok := plans.Aliases[plan]
	return alias, ok
}

// Event is the stored ledger document for one attempt: the field names and value types the
// Python gateway writes to llm_gateway_attempts.
func Event(inv Invocation, a Attempt, p Priced, sub Subscription, plans Plans) map[string]any {
	usage := a.Receipt.Usage
	if usage.CacheStatus == "" {
		usage.CacheStatus = CacheNotReported
	}
	doc := map[string]any{
		"attempt_id": AttemptID(inv.ID, a.Ordinal), "invocation_id": inv.ID,
		"occurred_at": isoformat(inv.OccurredAt), "date": inv.OccurredAt.UTC().Format(time.DateOnly),
		"request_id": inv.RequestID, "caller": inv.Caller.Name, "user_uid": nullable(inv.Caller.UserUID),
		"feature": nullable(inv.Feature), "api_surface": inv.APISurface, "payer": string(inv.Payer),
		"app_platform":    nullable(inv.Caller.AppPlatform),
		"product_lane":    presentOr(inv.Caller.ProductLane, inv.Caller.HasProductLane),
		"client_platform": presentOr(inv.Caller.ClientPlatform, inv.Caller.HasClient),
		"provider":        a.Provider, "configured_model": a.ConfiguredModel,
		"actual_model_version": nullable(a.Receipt.ModelVersion), "traffic_type": nullable(a.Receipt.TrafficType),
		"route_artifact_id": nullable(a.RouteArtifactID), "retry_ordinal": int64(a.RetryOrdinal),
		"fallback_reason": nullable(a.FallbackReason), "outcome": string(a.Outcome), "error_class": a.ErrorClass,
		"usage_status": string(a.Status), "prompt_tokens": usage.PromptTokens,
		"cached_input_tokens": usage.CachedInputTokens, "uncached_input_tokens": usage.UncachedInputTokens,
		"output_tokens": usage.OutputTokens, "reasoning_tokens": usage.ReasoningTokens,
		"output_tokens_include_reasoning": usage.OutputIncludesReasoning,
		"tool_use_prompt_tokens":          usage.ToolUsePromptTokens, "cache_write_tokens": usage.CacheWriteTokens,
		"cache_write_ttl": nullable(usage.CacheWriteTTL), "total_tokens": usage.TotalTokens,
		"cache_status": string(usage.CacheStatus), "lane_id": a.LaneID, "resolved_model": nil,
		"cache_mode": a.CacheMode, "cacheable_prefix_tokens": a.CacheablePrefixTokens,
		"cache_field_reported":        usage.CacheStatus != CacheNotReported && usage.CacheStatus != CacheNotApplicable,
		"cache_storage_token_seconds": int64(0), "unit_type": "tokens", "image_count": int64(0),
		"image_size": nil, "image_quality": nil, "cost_status": string(p.Status),
		"estimated_cost_micro_usd":          amount(max(p.MicroUSD, 0), p.HasCost),
		"estimated_cache_savings_micro_usd": amount(p.SavingsMicroUSD, p.HasSavings),
		"rate_card_id":                      nullable(p.RateCardID), "cost_basis": p.Basis,
		"provider_response_id": nullable(a.Receipt.ResponseID),
		"subscription_tier":    Tier(inv.Caller.UserUID, sub),
	}
	if inv.Scope != "" {
		doc["idempotency_scope"] = inv.Scope
	}
	if inv.Environment != "" {
		doc["idempotency_environment"] = inv.Environment
	}
	plan, attributed := PlanID(inv.Caller.UserUID, sub, plans)
	doc["plan_id"], doc["plan_attribution_status"] = nullable(plan), pickText(attributed, "complete", "missing")
	attribution, exclusion := costAttribution(inv.Payer, p)
	doc["cost_attribution_status"] = attribution
	if exclusion != "" {
		doc["cost_exclusion"] = exclusion
	}
	return doc
}

// costAttribution says whether an attempt's cost is in the cost-of-goods report, left out on
// purpose, or missing.
func costAttribution(payer Payer, p Priced) (status, exclusion string) {
	switch {
	case payer == PayerBYOK:
		return "excluded", "byok_provider_cost"
	case p.HasCost && p.Status != CostNotOmi:
		return "complete", ""
	case p.Status == CostNotOmi:
		return "excluded", "provider_not_omi_cost"
	}
	return "missing", ""
}

// Rollup is the per-user-day aggregate change for one or more attempts.
type Rollup struct {
	// Key is the document id, "<date>_<uid hash>".
	Key        string
	Fields     map[string]any
	Increments map[string]int64
}

// RollupFor builds the per-user-day change for one attempt. uidHash is the first sixteen hex
// characters of SHA-256 of the uid; an attempt with no uid has no rollup, because no reader
// can ask for it and one shared document would take every anonymous write.
func RollupFor(inv Invocation, a Attempt, p Priced, sub Subscription, plans Plans, uidHash string) (Rollup, bool) {
	if inv.Caller.UserUID == "" || uidHash == "" {
		return Rollup{}, false
	}
	date := inv.OccurredAt.UTC().Format(time.DateOnly)
	plan, _ := PlanID(inv.Caller.UserUID, sub, plans)
	platform := inv.Caller.AppPlatform
	if platform == "" {
		platform = "unattributed"
	}
	out := Rollup{
		Key: date + "_" + uidHash,
		Fields: map[string]any{
			"date": date, "uid_hash": uidHash, "app_platform": platform,
			"subscription_tier": Tier(inv.Caller.UserUID, sub), "plan_id": nullable(plan),
		},
		Increments: map[string]int64{"attempts": 1},
	}
	if cost := max(p.MicroUSD, 0); p.HasCost && cost > 0 {
		out.Increments["cost_micro_usd_sum"] = cost
		out.Increments[providerCostField(a.Provider)] = cost
		out.Increments["fc_"+FeatureClass(inv.Feature)] = cost
	}
	if p.Status != CostEstimated {
		out.Increments["attempts_unpriced"] = 1
	}
	return out, true
}

// MergeRollups folds a later attempt's change into an earlier one for the same document:
// counters add, last-seen attribution overwrites.
func MergeRollups(into, next Rollup) Rollup {
	maps.Copy(into.Fields, next.Fields)
	for name, delta := range next.Increments {
		into.Increments[name] += delta
	}
	return into
}

func providerCostField(provider string) string {
	switch strings.ToLower(PyStrip(provider)) {
	case "openai":
		return "cost_openai"
	case "gemini":
		return "cost_gemini"
	}
	return "cost_other_provider"
}

// FeatureClass buckets a usage feature the way the finance ledger reader does.
func FeatureClass(feature string) string {
	feature = strings.ToLower(PyStrip(feature))
	switch {
	case feature == "":
		return "extraction"
	case strings.HasPrefix(feature, "desktop_"):
		return "desktop"
	case feature == "proactive_notification":
		return "proactive_notification"
	case strings.HasPrefix(feature, "chat"), strings.HasPrefix(feature, "persona"):
		return "chat"
	case feature == "translation":
		return "translation"
	case strings.Contains(feature, "embedding"):
		return "embeddings"
	}
	return "extraction"
}

// isoformat is datetime.isoformat() for a UTC time: microseconds are written only when they
// are not zero.
func isoformat(t time.Time) string {
	t = t.UTC().Truncate(time.Microsecond)
	if t.Nanosecond() == 0 {
		return t.Format("2006-01-02T15:04:05+00:00")
	}
	return t.Format("2006-01-02T15:04:05.000000+00:00")
}

func nullable(s string) any {
	if s == "" {
		return nil
	}
	return s
}

func presentOr(s string, present bool) any {
	if !present {
		return nil
	}
	return s
}

func amount(n int64, has bool) any {
	if !has {
		return nil
	}
	return n
}

func pickText(condition bool, yes, no string) string {
	if condition {
		return yes
	}
	return no
}
