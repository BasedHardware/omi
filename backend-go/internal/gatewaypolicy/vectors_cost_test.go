package gatewaypolicy

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/gatewaypolicy/rules"
)

func day(t *testing.T, text string) time.Time {
	t.Helper()
	parsed, err := time.Parse(time.DateOnly, text)
	if err != nil {
		t.Fatalf("vector date %q: %v", text, err)
	}
	// Noon, as the generator pins Python's clock: the rule must reduce it to the UTC day.
	return parsed.Add(12 * time.Hour)
}

// usageFrom builds a Usage from a vector's ProviderUsage fields, with Python's defaults
// for the fields a vector leaves out.
func usageFrom(raw fields) rules.Usage {
	usage := rules.Usage{
		PromptTokens:             raw.num("prompt_tokens"),
		CachedInputTokens:        raw.num("cached_input_tokens"),
		UncachedInputTokens:      raw.num("uncached_input_tokens"),
		OutputTokens:             raw.num("output_tokens"),
		ReasoningTokens:          raw.num("reasoning_tokens"),
		OutputIncludesReasoning:  raw.flag("output_tokens_include_reasoning"),
		ToolUsePromptTokens:      raw.num("tool_use_prompt_tokens"),
		CacheWriteTokens:         raw.num("cache_write_tokens"),
		CacheWriteTTL:            raw.str("cache_write_ttl"),
		CacheStorageTokenSeconds: raw.num("cache_storage_token_seconds"),
		TotalTokens:              raw.num("total_tokens"),
		CacheStatus:              rules.CacheStatus(raw.str("cache_status")),
		Unit:                     rules.UnitTokens,
		ImageCount:               raw.num("image_count"),
		ImageSize:                raw.str("image_size"),
		ImageQuality:             raw.str("image_quality"),
	}
	if complete, stated := raw["cache_operation_usage_complete"].(bool); stated {
		usage.CacheUsageIncomplete = !complete
	}
	if unit, stated := raw["unit_type"].(string); stated {
		usage.Unit = rules.UsageUnit(unit)
	}
	return usage
}

func estimate(t *testing.T, w world, in fields) fields {
	t.Helper()
	raw, hasUsage := in["usage"].(map[string]any)
	got := w.snapshot.EstimateCost(rules.CostInput{
		Payer: in.str("payer"), Provider: in.str("provider"), Model: in.str("model"),
		Usage: usageFrom(raw), HasUsage: hasUsage, UsageStatus: rules.UsageStatus(in.str("usage_status")),
		TrafficType: in.str("traffic_type"), At: day(t, in.str("at")),
	})
	var cost, savings any
	if got.HasCost {
		cost = got.CostMicroUSD
	}
	if got.HasSavings {
		savings = got.CacheSavingsMicroUSD
	}
	return fields{
		"cost_status": string(got.Status), "cost_micro_usd": cost, "cache_savings_micro_usd": savings,
		"rate_card_id": got.RateCardID, "cost_basis": got.Basis,
	}
}

func TestCostVectors(t *testing.T) {
	runVectors(t, "cost", 500, func(w world, in fields) fields { return estimate(t, w, in) })
}

func rate(r rules.Rate) any {
	if !r.Known {
		return nil
	}
	return r.MicroUSD
}

func rateCard(t *testing.T, w world, in fields) fields {
	t.Helper()
	cards := w.config.RateCards
	switch in.str("kind") {
	case "on_date":
		card, _ := rules.RateCardFor(cards, in.str("provider"), in.str("model"), day(t, in.str("at")))
		return fields{"rate_card_id": card.ID}
	case "by_id":
		card, _ := rules.RateCardByID(cards, in.str("provider"), in.str("model"), in.str("rate_card_id"))
		return fields{"rate_card_id": card.ID}
	case "tier":
		card, found := rules.RateCardByID(cards, in.str("provider"), in.str("model"), in.str("rate_card_id"))
		if !found {
			t.Fatalf("tier vector names an unknown card %q", in.str("rate_card_id"))
		}
		tier := card.Tier(in.num("total_context_tokens"))
		return fields{
			"input_micro_usd_per_million":          tier.Input,
			"cached_input_micro_usd_per_million":   tier.CachedInput,
			"output_micro_usd_per_million":         tier.Output,
			"cache_write_micro_usd_per_million":    rate(tier.CacheWrite),
			"cache_write_1h_micro_usd_per_million": rate(tier.CacheWrite1h),
		}
	case "round":
		numerator := in.num("numerator")
		return fields{"micro_usd": rules.RoundMicroUSD(numerator), "half_toward_zero": rules.HalfTowardZero(numerator)}
	}
	t.Fatalf("unknown rate_card vector kind %q", in.str("kind"))
	return nil
}

func TestRateCardVectors(t *testing.T) {
	runVectors(t, "rate_card", 200, func(w world, in fields) fields { return rateCard(t, w, in) })
}

func orNull(text string) any {
	if text == "" {
		return nil
	}
	return text
}

func usageFields(u rules.Usage) fields {
	return fields{
		"prompt_tokens":                   u.PromptTokens,
		"cached_input_tokens":             u.CachedInputTokens,
		"uncached_input_tokens":           u.UncachedInputTokens,
		"output_tokens":                   u.OutputTokens,
		"reasoning_tokens":                u.ReasoningTokens,
		"output_tokens_include_reasoning": u.OutputIncludesReasoning,
		"tool_use_prompt_tokens":          u.ToolUsePromptTokens,
		"cache_write_tokens":              u.CacheWriteTokens,
		"cache_write_ttl":                 orNull(u.CacheWriteTTL),
		"cache_storage_token_seconds":     u.CacheStorageTokenSeconds,
		"cache_operation_usage_complete":  !u.CacheUsageIncomplete,
		"total_tokens":                    u.TotalTokens,
		"cache_status":                    string(u.CacheStatus),
		"unit_type":                       string(u.Unit),
		"image_count":                     u.ImageCount,
		"image_size":                      orNull(u.ImageSize),
		"image_quality":                   orNull(u.ImageQuality),
	}
}

func normalise(t *testing.T, in fields) rules.ResponseMetadata {
	t.Helper()
	response := in.obj("response")
	switch in.str("family") {
	case "openai":
		return rules.OpenAIUsage(response, in.flag("cache_requested"))
	case "vertex":
		return rules.VertexUsage(response)
	case "anthropic":
		return rules.AnthropicUsage(response, in.flag("cache_requested"), in.str("cache_write_ttl"))
	}
	t.Fatalf("unknown usage family %q", in.str("family"))
	return rules.ResponseMetadata{}
}

func TestUsageVectors(t *testing.T) {
	runVectors(t, "usage", 140, func(_ world, in fields) fields {
		meta := normalise(t, in)
		var usage, tokenUsage any
		if meta.HasUsage {
			usage = usageFields(meta.Usage)
		}
		switch meta.TokenUsage {
		case rules.NotChecked:
		case rules.Incomplete:
			tokenUsage = false
		case rules.Complete:
			tokenUsage = true
		}
		return fields{
			"usage": usage, "provider_response_id": meta.ProviderResponseID,
			"actual_model_version": meta.ActualModelVersion, "traffic_type": meta.TrafficType,
			"billable_usage_complete": meta.BillableUsageComplete, "token_usage_complete": tokenUsage,
		}
	})
}

func TestProactivityEnvelopeVectors(t *testing.T) {
	runVectors(t, "proactivity_envelope", 6, func(w world, in fields) fields {
		ref := rules.ProviderRef{Provider: in.str("provider"), Model: in.str("model")}
		microUSD, card, denied := w.snapshot.ProactivityWorstCase(
			ref, day(t, in.str("at")), in.num("serialized_bytes"), in.num("output_tokens"), ref.Provider == "openrouter")
		if denied != "" {
			return fields{"denied": denied}
		}
		return fields{"worst_case_micro_usd": microUSD, "rate_card_id": card}
	})
}
