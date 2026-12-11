package payments

import (
	"encoding/json"
	"fmt"
	"strings"
	"time"
)

// PriceIDs lists configured purchase targets by interval.
type PriceIDs struct{ Monthly, Annual string }

// Config carries the Python billing settings used by Slice 1.
type Config struct {
	CatalogBudget                                     *time.Duration
	Prices                                            map[string]PriceIDs
	RecognizedPrices                                  map[string]string
	ChatLimits                                        map[string]int64
	PlusMinutes                                       *int64
	DesktopVersion, WindowsVersion, MobileVersion     string
	MultiPlan                                         bool
	CurrencyMode                                      string
	LocalAmounts                                      LocalAmounts
	Markup                                            float64
	NewOwnerEnabled                                   bool
	NewOwnerCoupon                                    string
	PlayAll, PlayKeyConfigured                        bool
	PlayMinimum                                       int
	PlayCohort                                        string
	ReferralSecret, ReferralBase, ReferralEnvironment string
	ReferralCampaign                                  bool
}

// LocalAmounts maps validated country codes to the operator-approved Stripe amounts.
type LocalAmounts struct {
	Countries  map[string]string
	Currencies map[string]intervalAmounts
}

type intervalAmounts struct {
	Monthly int64 `json:"monthly"`
	Annual  int64 `json:"annual"`
}

// ParseLocalAmounts drops an invalid table or invalid rows, preserving the USD default.
func ParseLocalAmounts(raw string) LocalAmounts {
	var payload struct {
		Countries  map[string]json.RawMessage `json:"countries"`
		Currencies map[string]json.RawMessage `json:"currencies"`
	}
	if json.Unmarshal([]byte(raw), &payload) != nil {
		return LocalAmounts{}
	}
	table := LocalAmounts{Countries: make(map[string]string), Currencies: make(map[string]intervalAmounts)}
	for country, row := range payload.Countries {
		var currency string
		if json.Unmarshal(row, &currency) == nil {
			table.Countries[country] = currency
		}
	}
	for currency, row := range payload.Currencies {
		var amounts intervalAmounts
		if json.Unmarshal(row, &amounts) == nil {
			table.Currencies[currency] = amounts
		}
	}
	return table
}

type plan struct {
	id, title, description, subtitle, eyebrow, annual string
	questionLimit                                     *int64
	centLimit                                         *int64
	overage                                           bool
}

const (
	basic     = "basic"
	neo       = "unlimited"
	operator  = "operator"
	architect = "architect"
	plus      = "plus"
	pro       = "unlimited_v2"
)

func planDetails(id string, c Config) plan {
	questions := func(defaultLimit int64) *int64 {
		if n, ok := c.ChatLimits[id]; ok {
			return &n
		}
		return &defaultLimit
	}
	switch id {
	case neo:
		n := questions(200)
		description := fmt.Sprintf("%d chat questions per month", *n)
		return plan{neo, "Neo", description + ". Shared with mobile and web.", description, "Starter", "Save ~17% with annual billing.", n, nil, true}
	case operator:
		n := questions(500)
		description := fmt.Sprintf("%d chat questions per month", *n)
		return plan{operator, "Operator", description + ". Shared with mobile and web.", description, "Most popular", "Save ~17% with annual billing.", n, nil, true}
	case architect:
		cents := int64(40000)
		if n, ok := c.ChatLimits[id]; ok {
			cents = n
		}
		return plan{architect, "Architect", "Power-user AI for heavy agentic workflows and vibe coding.", "Power-user AI — thousands of chats + agentic automations", "Automation + coding", "Save with annual billing.", nil, &cents, true}
	case plus:
		minutes := int64(1500)
		if c.PlusMinutes != nil {
			minutes = *c.PlusMinutes
		}
		description := fmt.Sprintf("%s minutes of transcription per month", grouped(minutes))
		return plan{plus, "Plus", description + ".", description, "For everyday use", "Save with annual billing.", questions(200), nil, false}
	case pro:
		return plan{pro, "Omi Pro", "Unlimited transcription — record all day.", "Unlimited transcription", "Most popular", "Save with annual billing.", questions(1000), nil, false}
	default:
		return plan{id: basic, title: "Free", questionLimit: questions(30)}
	}
}

func (c Config) newOwnerPrice() string { return strings.TrimSpace(c.Prices[pro].Annual) }
