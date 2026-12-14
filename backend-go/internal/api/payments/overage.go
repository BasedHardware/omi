package payments

import (
	"context"
	"fmt"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type overageResponse struct {
	Plan              string             `json:"plan"`
	PlanType          string             `json:"plan_type"`
	IsOverage         bool               `json:"is_overage_plan"`
	IncludedQuestions *int64             `json:"included_questions"`
	IncludedCost      *float64           `json:"included_cost_usd"`
	UsedQuestions     int64              `json:"used_questions"`
	ExcessQuestions   int64              `json:"excess_questions"`
	RealCost          float64            `json:"real_cost_usd"`
	Overage           float64            `json:"overage_usd"`
	Markup            float64            `json:"markup_multiplier"`
	MarkupPercent     float64            `json:"markup_percent"`
	ResetAt           int64              `json:"reset_at"`
	Title             string             `json:"explainer_title"`
	Body              string             `json:"explainer_body"`
	ProviderRates     map[string]float64 `json:"provider_reference_rates"`
	BYOK              bool               `json:"byok_available"`
}

const overageCopy = "Your paid plan includes a monthly AI-usage allowance. If you go over, Omi " +
	"doesn't cut you off — you stay fully functional and we charge only for " +
	"the extra usage, billed to the card on file at the end of your cycle.\n\n" +
	"How the charge is computed:\n" +
	"  • We sum the real provider cost (Claude, Gemini, Deepgram, etc.) of the " +
	"usage past your included allowance.\n" +
	"  • We add a %.0f%% buffer on top to cover infra and pricing variance.\n" +
	"  • That's it — no surge pricing, no hidden fees.\n\n" +
	"A typical chat question costs roughly $0.01–$0.05 of real compute. Heavy " +
	"RAG or agentic questions cost a bit more.\n\n" +
	"Prefer predictable billing? Bring your own API keys in Settings → Developer " +
	"API Keys and pay providers directly — Omi is free when BYOK is active."

func (p Ports) overage(ctx context.Context, call apix.Call, _ struct{}) (overageResponse, error) {
	id, usage, err := p.Entitlements.Overage(ctx, call)
	if err != nil {
		return overageResponse{}, readFailure(err, "")
	}
	details := planDetails(id, p.Config)
	name := details.title
	if id == operator {
		name = "Pro"
	}
	markup := p.Config.Markup
	percent := (markup - 1) * 100
	response := overageResponse{
		Plan: name, PlanType: details.id, IsOverage: details.overage, IncludedQuestions: details.questionLimit,
		UsedQuestions: usage.Questions, RealCost: rounded(usage.Cost, 4), Markup: markup,
		MarkupPercent: rounded(percent, 2), ResetAt: usage.Reset, BYOK: true,
		Title: "What happens past your monthly limit?", Body: fmt.Sprintf(overageCopy, percent),
		ProviderRates: map[string]float64{
			"claude_sonnet_input_per_mtok": 3, "claude_sonnet_output_per_mtok": 15,
			"gemini_flash_input_per_mtok": .30, "gemini_flash_output_per_mtok": 2.50,
			"gpt_4_1_mini_input_per_mtok": .40, "gpt_4_1_mini_output_per_mtok": 1.60,
			"deepgram_nova_per_min": .0043,
		},
	}
	if details.centLimit != nil {
		limit := float64(*details.centLimit) / 100
		response.IncludedCost = &limit
		if response.RealCost > limit {
			response.Overage = rounded((response.RealCost-limit)*markup, 4)
		}
	}
	if details.overage && details.questionLimit != nil && usage.Questions > *details.questionLimit && usage.Questions > 0 {
		response.ExcessQuestions = usage.Questions - *details.questionLimit
		response.Overage = rounded(float64(response.ExcessQuestions)/float64(usage.Questions)*response.RealCost*markup, 4)
	}
	return response, nil
}

func rounded(n float64, places int) float64 {
	value, err := strconv.ParseFloat(strconv.FormatFloat(n, 'f', places, 64), 64)
	if err != nil {
		return n
	}
	return value
}
