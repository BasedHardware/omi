package rules

import (
	"strings"
	"time"
)

// CostStatus says how much an attempt's cost figure can be trusted.
type CostStatus string

// The cost statuses.
const (
	CostEstimated     CostStatus = "estimated"
	CostUnpriced      CostStatus = "unpriced"
	CostIndeterminate CostStatus = "indeterminate"
	CostNotOmi        CostStatus = "not_omi_cost"
)

// UsageStatus says whether the provider reported usage for an attempt.
type UsageStatus string

// The usage statuses.
const (
	UsageConfirmed     UsageStatus = "confirmed"
	UsageNotReported   UsageStatus = "not_reported"
	UsageIndeterminate UsageStatus = "indeterminate"
)

// Cost bases: the closed vocabulary that says how an estimate was made, or why not.
const (
	BasisBYOK                     = "byok_not_omi_cogs"
	BasisUsageIndeterminate       = "usage_indeterminate"
	BasisNoUsage                  = "provider_did_not_report_usage"
	BasisImageCardMissing         = "image_rate_card_missing"
	BasisImageAuto                = "per_image_generation_auto_estimate_excludes_prompt_input_tokens"
	BasisImage                    = "per_image_generation_rate_excludes_prompt_input_tokens"
	BasisUnitRateMissing          = "non_token_unit_rate_missing"
	BasisCardMissing              = "rate_card_missing"
	BasisCacheUsageMissing        = "cache_operation_usage_missing"
	BasisStorageRateMissing       = "cache_storage_rate_missing"
	BasisWriteRateMissing         = "cache_write_rate_missing_or_mixed_ttl"
	BasisMarginal                 = "marginal_token_rates_excludes_cache_storage"
	BasisFlex                     = "flex_batch_token_rates_excludes_cache_storage"
	BasisTokensAndStorage         = "token_and_committed_cache_storage_rates"
	BasisUsageOutOfRange          = "usage_out_of_range"
	tokensPerMillion        int64 = 1_000_000
	secondsPerHour          int64 = 3600
	// maxTokens and maxTokenSeconds bound usage so that the cost numerator fits in int64
	// with the rate bounds enforced at load. No real request approaches either.
	maxTokens       int64 = 1 << 32
	maxTokenSeconds int64 = 1 << 40
)

// Estimate is the cost of one provider attempt. A cost that could not be computed is
// reported as unpriced or indeterminate with HasCost false: it is never reported as zero.
type Estimate struct {
	Status       CostStatus
	CostMicroUSD int64
	HasCost      bool
	// CacheSavingsMicroUSD is the input bill avoided by caching, net of cache-write
	// premiums. It is negative for a cache write that no read has yet repaid.
	CacheSavingsMicroUSD int64
	HasSavings           bool
	RateCardID           string
	Basis                string
}

// Tier is the set of per-token rates that applies to one request.
type Tier struct {
	Input        int64
	CachedInput  int64
	Output       int64
	CacheWrite   Rate
	CacheWrite1h Rate
}

// Tier picks the short- or long-context rates. totalContext is the request's whole input
// context: uncached, cached and cache-write tokens together, never output tokens. The long
// tier applies to the whole request once the context is strictly above the threshold.
func (c RateCard) Tier(totalContext int64) Tier {
	if c.LongContextThreshold.Known && totalContext > c.LongContextThreshold.MicroUSD && c.LongContextInput.Known {
		return Tier{
			Input:        c.LongContextInput.MicroUSD,
			CachedInput:  c.LongContextCachedInput.MicroUSD,
			Output:       c.LongContextOutput.MicroUSD,
			CacheWrite:   c.LongContextCacheWrite,
			CacheWrite1h: c.LongContextWrite1h,
		}
	}
	return Tier{Input: c.Input, CachedInput: c.CachedInput, Output: c.Output, CacheWrite: c.CacheWrite, CacheWrite1h: c.CacheWrite1h}
}

func cardKey(provider, model string) (string, string) {
	return strings.ToLower(pyTrim(provider)), pyTrim(model)
}

// utcDay is the UTC calendar day of t as a time at midnight.
func utcDay(t time.Time) time.Time {
	year, month, day := t.UTC().Date()
	return time.Date(year, month, day, 0, 0, 0, 0, time.UTC)
}

// RateCardFor returns the card in effect for a provider and model on the UTC day of at:
// the one with the latest start not after that day. A card with no start counts as the
// earliest.
func RateCardFor(cards []RateCard, provider, model string, at time.Time) (RateCard, bool) {
	provider, model = cardKey(provider, model)
	day := utcDay(at)
	var best RateCard
	found := false
	for _, card := range cards {
		if card.Provider != provider || card.Model != model || card.EffectiveFrom.After(day) {
			continue
		}
		if !found || card.EffectiveFrom.After(best.EffectiveFrom) {
			best, found = card, true
		}
	}
	return best, found
}

// RateCardByID returns the card recorded on a stored ledger event. An unknown id, or an id
// that belongs to another provider or model, is not found: it never falls through to the
// current price.
func RateCardByID(cards []RateCard, provider, model, id string) (RateCard, bool) {
	provider, model = cardKey(provider, model)
	for _, card := range cards {
		if card.Provider == provider && card.Model == model && card.ID == id {
			return card, true
		}
	}
	return RateCard{}, false
}

// RoundMicroUSD divides a per-million numerator by one million, rounding half away from zero.
func RoundMicroUSD(numerator int64) int64 {
	if numerator >= 0 {
		return (numerator + tokensPerMillion/2) / tokensPerMillion
	}
	return -((-numerator + tokensPerMillion/2) / tokensPerMillion)
}

// HalfTowardZero halves a signed numerator, dropping the remainder toward zero, so that a
// negative saving is not rounded further from zero than a positive one.
func HalfTowardZero(value int64) int64 {
	return value / 2
}

// CostInput is one provider attempt to price.
type CostInput struct {
	// Payer is "byok" when the caller's own key paid; anything else is an Omi cost.
	Payer    string
	Provider string
	Model    string
	Usage    Usage
	// HasUsage is false when the provider reported no usage at all.
	HasUsage    bool
	UsageStatus UsageStatus
	// TrafficType is the provider's service tier for the attempt ("flex", "ON_DEMAND", ...).
	TrafficType string
	// At is when the attempt happened; it selects the rate card.
	At time.Time
}

func unpriced(basis, cardID string) Estimate {
	return Estimate{Status: CostUnpriced, Basis: basis, RateCardID: cardID}
}

// EstimateCost prices one provider attempt in integer micro-USD from the rate cards.
// Unknown models, unreported usage, non-token units and cache writes without a documented
// rate are unpriced, never zero.
func EstimateCost(cards []RateCard, images []ImageRateCard, in CostInput) Estimate {
	switch {
	case in.Payer == "byok":
		return Estimate{Status: CostNotOmi, HasCost: true, HasSavings: true, Basis: BasisBYOK}
	case in.UsageStatus == UsageIndeterminate:
		return Estimate{Status: CostIndeterminate, Basis: BasisUsageIndeterminate}
	case !in.HasUsage:
		return unpriced(BasisNoUsage, "")
	case in.Usage.Unit == UnitImages:
		return estimateImages(images, in)
	case in.Usage.Unit != UnitTokens:
		return unpriced(BasisUnitRateMissing, "")
	}
	card, found := RateCardFor(cards, in.Provider, in.Model, in.At)
	if !found {
		return unpriced(BasisCardMissing, "")
	}
	return estimateTokens(card, in)
}

func estimateImages(images []ImageRateCard, in CostInput) Estimate {
	provider, model := cardKey(in.Provider, in.Model)
	usage := in.Usage
	if usage.ImageSize == "" || usage.ImageQuality == "" {
		return unpriced(BasisImageCardMissing, "")
	}
	for _, card := range images {
		if card.Provider != provider || card.Model != model || card.Size != usage.ImageSize || card.Quality != usage.ImageQuality {
			continue
		}
		if usage.ImageCount < 0 || usage.ImageCount > maxTokens {
			return unpriced(BasisUsageOutOfRange, card.ID)
		}
		basis := BasisImage
		if usage.ImageSize == "auto" || usage.ImageQuality == "auto" {
			basis = BasisImageAuto
		}
		return Estimate{
			Status: CostEstimated, CostMicroUSD: usage.ImageCount * card.MicroUSDPerImage, HasCost: true,
			RateCardID: card.ID, Basis: basis,
		}
	}
	return unpriced(BasisImageCardMissing, "")
}

func usageInRange(u Usage) bool {
	for _, tokens := range []int64{u.UncachedInputTokens, u.CachedInputTokens, u.OutputTokens, u.ReasoningTokens, u.CacheWriteTokens} {
		if tokens < 0 || tokens > maxTokens {
			return false
		}
	}
	return u.CacheStorageTokenSeconds >= 0 && u.CacheStorageTokenSeconds <= maxTokenSeconds
}

func estimateTokens(card RateCard, in CostInput) Estimate {
	usage := in.Usage
	switch {
	case usage.CacheUsageIncomplete:
		return unpriced(BasisCacheUsageMissing, card.ID)
	case usage.CacheStorageTokenSeconds != 0 && !card.CacheStorage.Known:
		return unpriced(BasisStorageRateMissing, card.ID)
	case !usageInRange(usage):
		return unpriced(BasisUsageOutOfRange, card.ID)
	}
	tier := card.Tier(usage.UncachedInputTokens + usage.CachedInputTokens + usage.CacheWriteTokens)
	writeRate := tier.CacheWrite
	if usage.CacheWriteTTL == "1h" {
		writeRate = tier.CacheWrite1h
	}
	if usage.CacheWriteTokens != 0 && (!writeRate.Known || usage.CacheWriteTTL == "mixed") {
		return unpriced(BasisWriteRateMissing, card.ID)
	}
	numerator := usage.UncachedInputTokens*tier.Input +
		usage.CachedInputTokens*tier.CachedInput +
		usage.BillableOutputTokens()*tier.Output
	// Savings compare the cache-aware input bill with the same tokens at this tier's
	// ordinary input rate, so a write premium counts against them.
	savings := usage.CachedInputTokens * (tier.Input - tier.CachedInput)
	if writeRate.Known {
		numerator += usage.CacheWriteTokens * writeRate.MicroUSD
		savings += usage.CacheWriteTokens * (tier.Input - writeRate.MicroUSD)
	}
	basis := BasisMarginal
	if provider, _ := cardKey(in.Provider, ""); provider == openAI && in.TrafficType == flexTier {
		// OpenAI bills Flex at half the Standard rates this card records.
		numerator /= 2
		savings = HalfTowardZero(savings)
		basis = BasisFlex
	}
	if usage.CacheStorageTokenSeconds != 0 {
		numerator += (usage.CacheStorageTokenSeconds*card.CacheStorage.MicroUSD + secondsPerHour - 1) / secondsPerHour
		basis = BasisTokensAndStorage
	}
	return Estimate{
		Status: CostEstimated, CostMicroUSD: RoundMicroUSD(numerator), HasCost: true,
		CacheSavingsMicroUSD: RoundMicroUSD(savings), HasSavings: true, RateCardID: card.ID, Basis: basis,
	}
}
