package main

import (
	"math"
	"net/url"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/edgestore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/paymentstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/payments"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Check the staged builder signature before Captain regenerates the mount list.
var _ func(*builder) (apix.Unit, error) = mountPayments

// mountPayments assembles the staged read routes for Captain registration.
func mountPayments(b *builder) (apix.Unit, error) {
	config := paymentConfig(b.Env)
	stage, stageSet := b.Env("OMI_ENV_STAGE")
	if !stageSet {
		stage = "local"
	}
	pepper, _ := b.Env("BYOK_FINGERPRINT_PEPPER")
	retire, _ := b.Env("LADDER_V1_RETIRE_PRO_ALIAS_ENABLED")
	store := paymentstore.New(b.Docs, b.Clock, paymentstore.Config{
		ReferralCampaign: config.ReferralCampaign, RetireProAlias: strings.EqualFold(retire, "true"),
		RolloutStage: strings.ToLower(strings.TrimSpace(stage)), BYOKPepper: pepper,
	})
	flagConfig := edgestore.FlagsConfig{Redis: b.Redis, VersionKey: edgestore.FlagsVersionKey}
	if b.FlagDocs != nil {
		flagConfig.Docs = b.FlagDocs
	}
	flags := edgestore.NewFlags(flagConfig, b.Clock, b.Log)
	// The demo mount uses no live payment provider. parityd supplies the loopback fixture.
	stripe, err := paymentstore.NewStripe("", "", b.Redis, b.Clock)
	if err != nil {
		return apix.Unit{}, err
	}
	return payments.Unit(payments.Ports{
		Entitlements: store, Access: paymentstore.NewAccess(store, flags), Stripe: stripe, YearlyPricing: stripe,
		Clock: b.Clock, Config: config,
	}), nil
}

func paymentConfig(env lookupEnv) payments.Config {
	value := func(key string) string { v, _ := env(key); return v }
	fallback := func(key, def string) string {
		if v, ok := env(key); ok {
			return v
		}
		return def
	}
	switchOff := strings.ToLower(strings.TrimSpace(value("NEW_BUYER_SINGLE_PLAN_ENABLED")))
	secret := value("PLAY_ACCOUNT_ID_HMAC_KEY")
	playMin := strings.TrimSpace(value("ANDROID_PLAY_BILLING_MIN_BUILD"))
	minimum, buildErr := strconv.Atoi(playMin)
	if buildErr != nil || len(playMin) > 9 || strings.Trim(playMin, "0123456789") != "" || minimum < 0 {
		minimum = 0
	}
	budget := paymentCatalogBudget(env)
	config := payments.Config{
		CatalogBudget:     &budget,
		DesktopVersion:    fallback("NEW_PLANS_MIN_DESKTOP_VERSION", "0.11.324"),
		WindowsVersion:    fallback("NEW_PLANS_MIN_WINDOWS_VERSION", "0.0.0"),
		MobileVersion:     fallback("NEW_PLANS_MIN_MOBILE_VERSION", "1.0.530"),
		MultiPlan:         switchOff == "off" || switchOff == "false" || switchOff == "0" || switchOff == "no",
		CurrencyMode:      strings.ToLower(strings.TrimSpace(value("STOREFRONT_LOCAL_CURRENCY"))),
		LocalAmounts:      payments.ParseLocalAmounts(value("STOREFRONT_LOCAL_CURRENCY_TABLE")),
		NewOwnerEnabled:   strings.EqualFold(strings.TrimSpace(value("NEW_OWNER_OFFER_ENABLED")), "true"),
		NewOwnerCoupon:    value("NEW_OWNER_OFFER_COUPON_ID"),
		PlayAll:           strings.EqualFold(strings.TrimSpace(value("ANDROID_BILLING")), "play"),
		PlayKeyConfigured: utf8.RuneCountInString(strings.TrimSpace(secret)) >= 32, PlayMinimum: minimum,
		PlayCohort:     value("ANDROID_PLAY_BILLING_COHORT"),
		ReferralSecret: value("ENCRYPTION_SECRET"), ReferralBase: value("REFERRAL_PUBLIC_BASE_URL"),
		ReferralCampaign: strings.EqualFold(value("OMI_REFERRAL_CAMPAIGN_ENABLED"), "true"),
	}
	if base, err := url.Parse(config.ReferralBase); err == nil && strings.EqualFold(base.Hostname(), "api.omiapi.com") {
		config.ReferralEnvironment = "dev"
	}
	paymentPrices(env, &config)
	paymentAllowances(env, &config)
	return config
}

func paymentCatalogBudget(env lookupEnv) time.Duration {
	get, _ := env("HTTP_GET_TIMEOUT")
	general, _ := env("HTTP_DEFAULT_TIMEOUT")
	override, _ := env("OMI_LIST_READ_BUDGET_SECONDS")
	budget := 24.0
	if seconds, err := strconv.ParseFloat(strings.TrimSpace(override), 64); err == nil && !math.IsNaN(seconds) {
		budget = max(0, seconds)
	} else if seconds, err := strconv.ParseFloat(strings.TrimSpace(get), 64); err == nil && seconds > 0 {
		budget = max(1, seconds-6)
	}
	wall := get
	if wall == "" {
		wall = general
	}
	if seconds, err := strconv.ParseFloat(strings.TrimSpace(wall), 64); err == nil && !math.IsNaN(seconds) {
		budget = min(budget, max(0, seconds-1))
	}
	return time.Duration(min(24, budget) * float64(time.Second))
}

func paymentPrices(env lookupEnv, c *payments.Config) {
	c.Prices = make(map[string]payments.PriceIDs)
	c.RecognizedPrices = make(map[string]string)
	for _, plan := range []struct{ id, prefix, alias string }{
		{"unlimited", "UNLIMITED", "NEO"}, {"operator", "OPERATOR", ""}, {"architect", "ARCHITECT", "PRO"},
		{"plus", "PLUS", ""}, {"unlimited_v2", "UNLIMITED_V2", ""},
	} {
		monthly, _ := env("STRIPE_" + plan.prefix + "_MONTHLY_PRICE_ID")
		annual, _ := env("STRIPE_" + plan.prefix + "_ANNUAL_PRICE_ID")
		c.Prices[plan.id] = payments.PriceIDs{Monthly: monthly, Annual: annual}
		for _, id := range []string{monthly, annual} {
			if id != "" {
				c.RecognizedPrices[id] = plan.id
			}
		}
		if plan.alias == "" {
			continue
		}
		for _, interval := range []string{"MONTHLY", "ANNUAL"} {
			if id, _ := env("STRIPE_" + plan.alias + "_" + interval + "_PRICE_ID"); id != "" {
				c.RecognizedPrices[id] = plan.id
			}
		}
	}
}

func paymentAllowances(env lookupEnv, c *payments.Config) {
	c.Markup = 1.15
	if raw, ok := env("OVERAGE_MARKUP_MULTIPLIER"); ok {
		if n, err := strconv.ParseFloat(strings.TrimSpace(raw), 64); err == nil && !math.IsNaN(n) && !math.IsInf(n, 0) {
			c.Markup = n
		}
	}
	c.ChatLimits = make(map[string]int64)
	for _, plan := range []struct{ id, prefix string }{
		{"basic", "FREE"}, {"unlimited", "NEO"}, {"operator", "OPERATOR"}, {"plus", "PLUS"}, {"unlimited_v2", "UNLIMITED_V2"},
	} {
		raw, _ := env(plan.prefix + "_CHAT_QUESTIONS_PER_MONTH")
		if n, err := strconv.ParseInt(strings.TrimSpace(raw), 10, 64); err == nil {
			c.ChatLimits[plan.id] = n
		}
	}
	if raw, _ := env("ARCHITECT_CHAT_COST_USD_PER_MONTH"); raw != "" {
		if n, err := strconv.ParseFloat(strings.TrimSpace(raw), 64); err == nil && !math.IsNaN(n) && !math.IsInf(n, 0) {
			c.ChatLimits["architect"] = int64(math.RoundToEven(n * 100))
		}
	}
	if raw, _ := env("PLUS_TIER_MINUTES_LIMIT_PER_MONTH"); raw != "" {
		if n, err := strconv.ParseInt(strings.TrimSpace(raw), 10, 64); err == nil {
			c.PlusMinutes = &n
		}
	}
}
