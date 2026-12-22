package gatewaypolicy

import (
	"fmt"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/gatewaypolicy/rules"
)

// The wire types are the compiled document exactly as export_config.py writes it. They
// exist only to be decoded and converted: nothing else in the package uses them.

type wireDocument struct {
	Schema         string          `json:"schema"`
	Lanes          []wireLane      `json:"lanes"`
	Routes         []wireRoute     `json:"routes"`
	CachePolicies  wireCache       `json:"cache_policies"`
	RateCards      []wireRateCard  `json:"rate_cards"`
	ImageRateCards []wireImageCard `json:"image_rate_cards"`
	VertexPT       wirePT          `json:"vertex_pt"`
}

type wireRef struct {
	Provider string `json:"provider"`
	Model    string `json:"model"`
}

type wireCapabilities struct {
	TextInput        *bool  `json:"text_input"`
	Streaming        *bool  `json:"streaming"`
	StructuredOutput string `json:"structured_output"`
	Tools            *bool  `json:"tools"`
	Translation      *bool  `json:"translation"`
}

type wireCredentialPolicy struct {
	Mode                       string   `json:"mode"`
	AllowBYOKToOmiPaidFallback *bool    `json:"allow_byok_to_omi_paid_fallback"`
	FallbackEligible           []string `json:"fallback_eligible_failure_classes"`
	NeverFallback              []string `json:"never_fallback_failure_classes"`
}

type wireTraits struct {
	Dream                   *bool  `json:"dream"`
	ServiceTierFlex         *bool  `json:"service_tier_flex"`
	SingleAttempt           *bool  `json:"single_attempt"`
	FlexFirstDefault        *bool  `json:"flex_first_default"`
	FlexFirstExcluded       *bool  `json:"flex_first_excluded"`
	FlexFirstTimeoutMs      int    `json:"flex_first_timeout_ms"`
	BackgroundFlexGate      string `json:"background_flex_gate"`
	BackgroundFlexReserveMs int    `json:"background_flex_reserve_ms"`
	CacheSeed               *bool  `json:"cache_seed"`
	OutlineCacheSwitch      *bool  `json:"outline_cache_switch"`
}

type wireLane struct {
	LaneID        string               `json:"lane_id"`
	Surface       string               `json:"surface"`
	Capabilities  wireCapabilities     `json:"capabilities"`
	Credential    wireCredentialPolicy `json:"credential_policy"`
	ActiveRoute   string               `json:"active_route"`
	LastKnownGood string               `json:"last_known_good"`
	Traits        wireTraits           `json:"traits"`
}

type wireRollout struct {
	Stage   string   `json:"stage"`
	Percent *float64 `json:"percent"`
}

type wireFallbackPolicy struct {
	FallbackOn      []string `json:"fallback_on"`
	NeverFallbackOn []string `json:"never_fallback_on"`
}

type wireRoute struct {
	RouteArtifactID      string               `json:"route_artifact_id"`
	LaneID               string               `json:"lane_id"`
	Surface              string               `json:"surface"`
	Primary              wireRef              `json:"primary"`
	Fallbacks            []wireRef            `json:"fallbacks"`
	ReservedCapacityOnly *bool                `json:"reserved_capacity_only"`
	DreamCapacityMode    string               `json:"dream_capacity_mode"`
	Location             string               `json:"location"`
	ProviderOptions      map[string]any       `json:"provider_options"`
	OutputBudget         *int                 `json:"output_budget_max_completion_tokens"`
	RequestMs            int                  `json:"request_ms"`
	MaxAttempts          int                  `json:"max_attempts"`
	Capabilities         wireCapabilities     `json:"capabilities"`
	Rollout              wireRollout          `json:"rollout"`
	Credential           wireCredentialPolicy `json:"credential_policy"`
	Fallback             wireFallbackPolicy   `json:"fallback_policy"`
	ContentDigest        string               `json:"content_digest"`
}

type wireCacheLane struct {
	Lane string `json:"lane"`
	Mode string `json:"mode"`
}

type wireCachePrefix struct {
	Prefix string `json:"prefix"`
	Mode   string `json:"mode"`
}

type wireCacheProvider struct {
	Provider string            `json:"provider"`
	Lanes    []wireCacheLane   `json:"lanes"`
	Prefixes []wireCachePrefix `json:"prefixes"`
}

type wireCache struct {
	Default   string              `json:"default"`
	Lanes     []wireCacheLane     `json:"lanes"`
	Prefixes  []wireCachePrefix   `json:"prefixes"`
	Providers []wireCacheProvider `json:"providers"`
}

type wireRateCard struct {
	RateCardID             string `json:"rate_card_id"`
	Provider               string `json:"provider"`
	Model                  string `json:"model"`
	EffectiveFrom          string `json:"effective_from"`
	Input                  *int64 `json:"input_micro_usd_per_million"`
	CachedInput            *int64 `json:"cached_input_micro_usd_per_million"`
	Output                 *int64 `json:"output_micro_usd_per_million"`
	CacheWrite             *int64 `json:"cache_write_micro_usd_per_million"`
	CacheWrite1h           *int64 `json:"cache_write_1h_micro_usd_per_million"`
	CacheStorage           *int64 `json:"cache_storage_micro_usd_per_million_token_hours"`
	AudioInput             *int64 `json:"audio_input_micro_usd_per_million"`
	LongContextThreshold   *int64 `json:"long_context_threshold_tokens"`
	LongContextInput       *int64 `json:"long_context_input_micro_usd_per_million"`
	LongContextCachedInput *int64 `json:"long_context_cached_input_micro_usd_per_million"`
	LongContextOutput      *int64 `json:"long_context_output_micro_usd_per_million"`
	LongContextCacheWrite  *int64 `json:"long_context_cache_write_micro_usd_per_million"`
	LongContextWrite1h     *int64 `json:"long_context_cache_write_1h_micro_usd_per_million"`
}

type wireImageCard struct {
	RateCardID       string `json:"rate_card_id"`
	Provider         string `json:"provider"`
	Model            string `json:"model"`
	Size             string `json:"size"`
	Quality          string `json:"quality"`
	MicroUSDPerImage *int64 `json:"micro_usd_per_image"`
}

type wireAnchor struct {
	Model  string `json:"model"`
	LaneID string `json:"lane_id"`
}

type wireDestination struct {
	Lane   string `json:"lane"`
	Action string `json:"action"`
}

type wirePT struct {
	CurrentModel         string            `json:"current_model"`
	TargetModel          string            `json:"target_model"`
	LunaModel            string            `json:"luna_model"`
	LunaFallback         wireRef           `json:"luna_fallback"`
	DreamModel           string            `json:"dream_model"`
	DreamLocation        string            `json:"dream_location"`
	Anchors              []wireAnchor      `json:"anchors"`
	ReservationModels    []string          `json:"reservation_models"`
	PinModels            []string          `json:"pin_models"`
	DefaultInactiveLane  string            `json:"default_inactive_lane"`
	InactiveDestinations []wireDestination `json:"inactive_destinations"`
}

// converter turns wire values into rule values and remembers the first value it refused.
type converter struct {
	err error
}

func (c *converter) refuse(format string, args ...any) {
	if c.err == nil {
		c.err = fmt.Errorf(format, args...)
	}
}

// closed converts a wire name into a member of a closed set, or refuses the document.
func closed[T any](c *converter, field, name string, parse func(string) (T, bool)) T {
	value, ok := parse(name)
	if !ok {
		c.refuse("%s: unknown value %q", field, name)
	}
	return value
}

func (c *converter) failureClasses(field string, names []string) []rules.FailureClass {
	classes := make([]rules.FailureClass, 0, len(names))
	for _, name := range names {
		classes = append(classes, closed(c, field, name, rules.ParseFailureClass))
	}
	return classes
}

func (c *converter) capabilities(field string, w wireCapabilities) rules.Capabilities {
	return rules.Capabilities{
		TextInput:        required(c, field+".text_input", w.TextInput),
		Streaming:        required(c, field+".streaming", w.Streaming),
		StructuredOutput: closed(c, field+".structured_output", w.StructuredOutput, rules.ParseStructuredOutput),
		Tools:            required(c, field+".tools", w.Tools),
		Translation:      required(c, field+".translation", w.Translation),
	}
}

func (c *converter) credentialPolicy(field string, w wireCredentialPolicy) rules.CredentialPolicy {
	return rules.CredentialPolicy{
		Mode:                       closed(c, field+".mode", w.Mode, rules.ParseCredentialMode),
		AllowBYOKToOmiPaidFallback: required(c, field+".allow_byok_to_omi_paid_fallback", w.AllowBYOKToOmiPaidFallback),
		FallbackEligible:           c.failureClasses(field+".fallback_eligible_failure_classes", w.FallbackEligible),
		NeverFallback:              c.failureClasses(field+".never_fallback_failure_classes", w.NeverFallback),
	}
}

func (c *converter) lane(w wireLane) rules.Lane {
	field := "lane " + w.LaneID
	return rules.Lane{
		ID:            w.LaneID,
		Surface:       closed(c, field+".surface", w.Surface, rules.ParseSurface),
		Capabilities:  c.capabilities(field+".capabilities", w.Capabilities),
		Credential:    c.credentialPolicy(field+".credential_policy", w.Credential),
		ActiveRoute:   w.ActiveRoute,
		LastKnownGood: w.LastKnownGood,
		Traits: rules.LaneTraits{
			Dream:                   required(c, field+".traits.dream", w.Traits.Dream),
			ServiceTierFlex:         required(c, field+".traits.service_tier_flex", w.Traits.ServiceTierFlex),
			SingleAttempt:           required(c, field+".traits.single_attempt", w.Traits.SingleAttempt),
			FlexFirstDefault:        required(c, field+".traits.flex_first_default", w.Traits.FlexFirstDefault),
			FlexFirstExcluded:       required(c, field+".traits.flex_first_excluded", w.Traits.FlexFirstExcluded),
			FlexFirstTimeoutMs:      w.Traits.FlexFirstTimeoutMs,
			BackgroundFlexGate:      closed(c, field+".traits.background_flex_gate", w.Traits.BackgroundFlexGate, rules.ParseBackgroundFlexGate),
			BackgroundFlexReserveMs: w.Traits.BackgroundFlexReserveMs,
			CacheSeed:               required(c, field+".traits.cache_seed", w.Traits.CacheSeed),
			OutlineCacheSwitch:      required(c, field+".traits.outline_cache_switch", w.Traits.OutlineCacheSwitch),
		},
	}
}

func refs(wire []wireRef) []rules.ProviderRef {
	out := make([]rules.ProviderRef, 0, len(wire))
	for _, ref := range wire {
		out = append(out, rules.ProviderRef(ref))
	}
	return out
}

func (c *converter) route(w wireRoute) rules.Route {
	field := "route " + w.RouteArtifactID
	return rules.Route{
		ID:                   w.RouteArtifactID,
		LaneID:               w.LaneID,
		Surface:              closed(c, field+".surface", w.Surface, rules.ParseSurface),
		Primary:              rules.ProviderRef(w.Primary),
		Fallbacks:            refs(w.Fallbacks),
		ReservedCapacityOnly: required(c, field+".reserved_capacity_only", w.ReservedCapacityOnly),
		DreamMode:            closed(c, field+".dream_capacity_mode", w.DreamCapacityMode, rules.ParseDreamMode),
		Location:             w.Location,
		ProviderOptions:      w.ProviderOptions,
		OutputBudget:         required(c, field+".output_budget_max_completion_tokens", w.OutputBudget),
		RequestMs:            w.RequestMs,
		MaxAttempts:          w.MaxAttempts,
		Capabilities:         c.capabilities(field+".capabilities", w.Capabilities),
		Rollout: rules.Rollout{
			Stage:   closed(c, field+".rollout.stage", w.Rollout.Stage, rules.ParseRolloutStage),
			Percent: required(c, field+".rollout.percent", w.Rollout.Percent),
		},
		Credential: c.credentialPolicy(field+".credential_policy", w.Credential),
		Fallback: rules.FallbackPolicy{
			FallbackOn:      c.failureClasses(field+".fallback_policy.fallback_on", w.Fallback.FallbackOn),
			NeverFallbackOn: c.failureClasses(field+".fallback_policy.never_fallback_on", w.Fallback.NeverFallbackOn),
		},
		ContentDigest: w.ContentDigest,
	}
}

func (c *converter) cacheTable(field string, lanes []wireCacheLane, prefixes []wireCachePrefix) rules.CacheTable {
	table := rules.CacheTable{Lanes: make(map[string]rules.CacheMode, len(lanes))}
	for _, entry := range lanes {
		if _, duplicate := table.Lanes[entry.Lane]; duplicate {
			c.refuse("%s: duplicate lane %q", field, entry.Lane)
		}
		table.Lanes[entry.Lane] = closed(c, field+" lane "+entry.Lane, entry.Mode, rules.ParseCacheMode)
	}
	for _, entry := range prefixes {
		mode := closed(c, field+" prefix "+entry.Prefix, entry.Mode, rules.ParseCacheMode)
		table.Prefixes = append(table.Prefixes, rules.CacheEntry{Prefix: entry.Prefix, Mode: mode})
	}
	return table
}

func (c *converter) cache(w wireCache) rules.CachePolicies {
	policies := rules.CachePolicies{
		Default:   closed(c, "cache_policies.default", w.Default, rules.ParseCacheMode),
		Global:    c.cacheTable("cache_policies", w.Lanes, w.Prefixes),
		Providers: make(map[string]rules.CacheTable, len(w.Providers)),
	}
	for _, provider := range w.Providers {
		field := "cache_policies provider " + provider.Provider
		if _, duplicate := policies.Providers[provider.Provider]; duplicate {
			c.refuse("%s: duplicate", field)
		}
		policies.Providers[provider.Provider] = c.cacheTable(field, provider.Lanes, provider.Prefixes)
	}
	return policies
}

// required distinguishes an explicit zero from a missing or null policy field.
func required[T any](c *converter, field string, value *T) T {
	if value == nil {
		c.refuse("%s is required", field)
		var zero T
		return zero
	}
	return *value
}

func optional(value *int64) rules.Rate {
	if value == nil {
		return rules.Rate{}
	}
	return rules.Rate{MicroUSD: *value, Known: true}
}

func (c *converter) rateCard(w wireRateCard) rules.RateCard {
	field := "rate card " + w.RateCardID
	var from time.Time
	if w.EffectiveFrom != "" {
		parsed, err := time.Parse(time.DateOnly, w.EffectiveFrom)
		if err != nil {
			c.refuse("%s.effective_from: %q is not a date", field, w.EffectiveFrom)
		}
		from = parsed
	}
	return rules.RateCard{
		ID:                     w.RateCardID,
		Provider:               w.Provider,
		Model:                  w.Model,
		EffectiveFrom:          from,
		Input:                  required(c, field+".input_micro_usd_per_million", w.Input),
		CachedInput:            required(c, field+".cached_input_micro_usd_per_million", w.CachedInput),
		Output:                 required(c, field+".output_micro_usd_per_million", w.Output),
		CacheWrite:             optional(w.CacheWrite),
		CacheWrite1h:           optional(w.CacheWrite1h),
		CacheStorage:           optional(w.CacheStorage),
		AudioInput:             optional(w.AudioInput),
		LongContextThreshold:   optional(w.LongContextThreshold),
		LongContextInput:       optional(w.LongContextInput),
		LongContextCachedInput: optional(w.LongContextCachedInput),
		LongContextOutput:      optional(w.LongContextOutput),
		LongContextCacheWrite:  optional(w.LongContextCacheWrite),
		LongContextWrite1h:     optional(w.LongContextWrite1h),
	}
}

func (c *converter) pt(w wirePT) rules.PTPolicy {
	policy := rules.PTPolicy{
		CurrentModel:         w.CurrentModel,
		TargetModel:          w.TargetModel,
		LunaModel:            w.LunaModel,
		LunaFallback:         rules.ProviderRef(w.LunaFallback),
		DreamModel:           w.DreamModel,
		DreamLocation:        w.DreamLocation,
		Anchors:              make(map[string]string, len(w.Anchors)),
		ReservationModels:    w.ReservationModels,
		PinModels:            w.PinModels,
		DefaultInactiveLane:  w.DefaultInactiveLane,
		InactiveDestinations: make(map[string]rules.PTActionKind, len(w.InactiveDestinations)),
	}
	for _, anchor := range w.Anchors {
		if _, duplicate := policy.Anchors[anchor.Model]; duplicate || anchor.Model == "" {
			c.refuse("vertex_pt.anchors: duplicate or empty model %q", anchor.Model)
		}
		policy.Anchors[anchor.Model] = anchor.LaneID
	}
	for _, destination := range w.InactiveDestinations {
		if _, duplicate := policy.InactiveDestinations[destination.Lane]; duplicate {
			c.refuse("vertex_pt.inactive_destinations: duplicate lane %q", destination.Lane)
		}
		policy.InactiveDestinations[destination.Lane] = closed(
			c, "vertex_pt.inactive_destinations "+destination.Lane, destination.Action, rules.ParsePTActionKind)
	}
	return policy
}

// convert builds the rule configuration from the decoded document. It refuses unknown
// names and duplicates; rules.ValidateConfig then checks what the values mean together.
func convert(w wireDocument) (rules.Config, error) {
	c := &converter{}
	config := rules.Config{
		Lanes:  make(map[string]rules.Lane, len(w.Lanes)),
		Routes: make(map[string]rules.Route, len(w.Routes)),
		Cache:  c.cache(w.CachePolicies),
		PT:     c.pt(w.VertexPT),
	}
	for _, lane := range w.Lanes {
		if _, duplicate := config.Lanes[lane.LaneID]; duplicate {
			c.refuse("duplicate lane %q", lane.LaneID)
		}
		config.Lanes[lane.LaneID] = c.lane(lane)
	}
	for _, route := range w.Routes {
		if _, duplicate := config.Routes[route.RouteArtifactID]; duplicate {
			c.refuse("duplicate route %q", route.RouteArtifactID)
		}
		config.Routes[route.RouteArtifactID] = c.route(route)
	}
	for _, card := range w.RateCards {
		config.RateCards = append(config.RateCards, c.rateCard(card))
	}
	for _, card := range w.ImageRateCards {
		config.ImageRateCards = append(config.ImageRateCards, rules.ImageRateCard{
			ID: card.RateCardID, Provider: card.Provider, Model: card.Model, Size: card.Size, Quality: card.Quality,
			MicroUSDPerImage: required(c, "image rate card "+card.RateCardID+".micro_usd_per_image", card.MicroUSDPerImage),
		})
	}
	return config, c.err
}
