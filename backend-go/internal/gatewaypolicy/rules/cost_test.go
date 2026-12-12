package rules

import (
	"testing"
	"time"
)

// priced is an Omi-paid Luna attempt late on 10 December 2026 UTC.
func priced(usage Usage) CostInput {
	usage.Unit = UnitTokens
	return CostInput{
		Payer: "omi", Provider: openAI, Model: lunaModel, Usage: usage, HasUsage: true, UsageStatus: UsageConfirmed,
		At: time.Date(2026, 12, 10, 23, 59, 0, 0, time.UTC),
	}
}

func TestEstimateCost(t *testing.T) {
	cards := testCards()
	unknown := priced(Usage{UncachedInputTokens: 1000})
	unknown.Model = "gpt-unknown"
	byok := priced(Usage{UncachedInputTokens: 1000})
	byok.Payer = "byok"
	flex := priced(Usage{UncachedInputTokens: 3, OutputTokens: 1})
	flex.TrafficType = "flex"
	noUsage := priced(Usage{})
	noUsage.HasUsage = false
	cases := []struct {
		name string
		in   CostInput
		want Estimate
	}{
		{
			"tokens are priced by the card in effect on the UTC day",
			priced(Usage{UncachedInputTokens: 1000, CachedInputTokens: 1000, OutputTokens: 100}),
			Estimate{
				Status: CostEstimated, CostMicroUSD: 3000, HasCost: true, CacheSavingsMicroUSD: 1800, HasSavings: true,
				RateCardID: "openai.luna.new", Basis: BasisMarginal,
			},
		},
		{
			"the day before a card starts the earlier card applies",
			CostInput{
				Payer: "omi", Provider: openAI, Model: lunaModel, HasUsage: true, UsageStatus: UsageConfirmed,
				Usage: Usage{UncachedInputTokens: 1000, Unit: UnitTokens},
				At:    time.Date(2026, 11, 30, 23, 59, 59, 0, time.UTC),
			},
			Estimate{Status: CostEstimated, CostMicroUSD: 1000, HasCost: true, HasSavings: true, RateCardID: "openai.luna.old", Basis: BasisMarginal},
		},
		{
			"a context above the threshold is priced wholly at the long-context rates",
			priced(Usage{UncachedInputTokens: 100_001}),
			Estimate{Status: CostEstimated, CostMicroUSD: 400_004, HasCost: true, HasSavings: true, RateCardID: "openai.luna.new", Basis: BasisMarginal},
		},
		{
			"OpenAI Flex is half price, rounded down before the final rounding",
			flex,
			Estimate{Status: CostEstimated, CostMicroUSD: 7, HasCost: true, HasSavings: true, RateCardID: "openai.luna.new", Basis: BasisFlex},
		},
		{
			"a cache write that no read has repaid is a negative saving",
			priced(Usage{CacheWriteTokens: 1000, CacheWriteTTL: "30m"}),
			Estimate{
				Status: CostEstimated, CostMicroUSD: 2500, HasCost: true, CacheSavingsMicroUSD: -500, HasSavings: true,
				RateCardID: "openai.luna.new", Basis: BasisMarginal,
			},
		},
		{"an unknown model is unpriced, never zero", unknown, Estimate{Status: CostUnpriced, Basis: BasisCardMissing}},
		{"usage the provider did not report is unpriced, never zero", noUsage, Estimate{Status: CostUnpriced, Basis: BasisNoUsage}},
		{
			"the caller's own key is not an Omi cost",
			byok, Estimate{Status: CostNotOmi, HasCost: true, HasSavings: true, Basis: BasisBYOK},
		},
		{
			"a one-hour cache write with no one-hour rate is unpriced",
			priced(Usage{CacheWriteTokens: 1000, CacheWriteTTL: "1h"}),
			Estimate{Status: CostUnpriced, RateCardID: "openai.luna.new", Basis: BasisWriteRateMissing},
		},
		{
			"cache storage with no storage rate is unpriced",
			priced(Usage{CacheStorageTokenSeconds: 3600}),
			Estimate{Status: CostUnpriced, RateCardID: "openai.luna.new", Basis: BasisStorageRateMissing},
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := EstimateCost(cards, nil, tc.in); got != tc.want {
				t.Errorf("EstimateCost = %+v, want %+v", got, tc.want)
			}
		})
	}
}

// Python integers do not overflow; Go's do. Usage that could overflow the cost arithmetic
// is reported as unpriced instead of being priced wrongly.
func TestEstimateRefusesOutOfRangeUsage(t *testing.T) {
	cards := testCards()
	cases := []struct {
		name  string
		usage Usage
	}{
		{"input tokens above the bound", Usage{UncachedInputTokens: maxTokens + 1}},
		{"cached tokens above the bound", Usage{CachedInputTokens: maxTokens + 1}},
		{"output tokens above the bound", Usage{OutputTokens: maxTokens + 1}},
		{"reasoning tokens above the bound", Usage{ReasoningTokens: maxTokens + 1}},
		{"cache-write tokens above the bound", Usage{CacheWriteTokens: maxTokens + 1}},
		{"negative tokens", Usage{UncachedInputTokens: -1}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			got := EstimateCost(cards, nil, priced(tc.usage))
			want := Estimate{Status: CostUnpriced, RateCardID: "openai.luna.new", Basis: BasisUsageOutOfRange}
			if got != want {
				t.Errorf("EstimateCost = %+v, want %+v", got, want)
			}
		})
	}
	atBound := EstimateCost(cards, nil, priced(Usage{UncachedInputTokens: maxTokens, OutputTokens: maxTokens}))
	if atBound.Status != CostEstimated || atBound.CostMicroUSD <= 0 {
		t.Errorf("usage at the bound = %+v, want a positive estimate", atBound)
	}
	images := EstimateCost(nil, testConfig().ImageRateCards, CostInput{
		Payer: "omi", Provider: openAI, Model: "gpt-image-1", HasUsage: true, UsageStatus: UsageConfirmed,
		Usage: Usage{Unit: UnitImages, ImageCount: maxTokens + 1, ImageSize: "1024x1024", ImageQuality: "low"},
	})
	if images != (Estimate{Status: CostUnpriced, RateCardID: "openai.image.low", Basis: BasisUsageOutOfRange}) {
		t.Errorf("image count above the bound = %+v", images)
	}
}

func TestRoundMicroUSDRoundsHalfAwayFromZero(t *testing.T) {
	for numerator, want := range map[int64]int64{
		0: 0, 499_999: 0, 500_000: 1, 1_499_999: 1, 1_500_000: 2, -499_999: 0, -500_000: -1, -1_500_000: -2,
	} {
		if got := RoundMicroUSD(numerator); got != want {
			t.Errorf("RoundMicroUSD(%d) = %d, want %d", numerator, got, want)
		}
	}
}
