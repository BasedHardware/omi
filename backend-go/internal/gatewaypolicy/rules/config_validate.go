package rules

import (
	"errors"
	"fmt"
	"slices"
	"strings"
)

const (
	// maxRateMicroUSD bounds a rate so that tokens times rate cannot overflow int64.
	maxRateMicroUSD = 1 << 28
	// maxStorageRateMicroUSD bounds the cache-storage rate, which multiplies token-seconds.
	maxStorageRateMicroUSD = 1 << 20
	maxOutputBudget        = 8192
	lanePrefix             = "omi:auto:"
	digestPrefix           = "sha256:"
	digestHexLen           = 64
)

// ValidateConfig refuses a configuration the gateway must not serve with. It repeats every
// check the Python loader makes (config_loader.py, schemas.py, dream_lanes.py) and adds the
// ones Python leaves to request time. The first problem found is returned.
func ValidateConfig(c Config) error {
	if err := validatePT(c.PT); err != nil {
		return err
	}
	if len(c.Lanes) == 0 || len(c.Routes) == 0 || len(c.RateCards) == 0 {
		return errors.New("lanes, routes and rate cards are required")
	}
	for id, lane := range c.Lanes {
		if err := validateLane(c, id, lane); err != nil {
			return fmt.Errorf("lane %s: %w", id, err)
		}
	}
	for id, route := range c.Routes {
		if err := validateRoute(c, id, route); err != nil {
			return fmt.Errorf("route %s: %w", id, err)
		}
	}
	if err := validateCache(c.Cache); err != nil {
		return fmt.Errorf("cache policies: %w", err)
	}
	return validateRateCards(c.RateCards, c.ImageRateCards)
}

func validLaneID(id string) bool {
	rest, ok := strings.CutPrefix(id, lanePrefix)
	if !ok || rest == "" || rest[0] == '-' {
		return false
	}
	for _, r := range rest {
		if (r < 'a' || r > 'z') && (r < '0' || r > '9') && r != '-' {
			return false
		}
	}
	return true
}

func validateLane(c Config, id string, lane Lane) error {
	if lane.ID != id || !validLaneID(id) {
		return errors.New("lane id must match omi:auto:<slug>")
	}
	if err := validateCapabilities(lane.Capabilities); err != nil {
		return err
	}
	if err := validateCredentialPolicy(lane.Credential); err != nil {
		return err
	}
	if lane.Traits.FlexFirstTimeoutMs <= 0 || lane.Traits.BackgroundFlexReserveMs <= 0 {
		return errors.New("flex timeouts must be positive")
	}
	for _, pointer := range []struct{ name, route string }{
		{"active_route", lane.ActiveRoute}, {"last_known_good", lane.LastKnownGood},
	} {
		route, ok := c.Routes[pointer.route]
		if !ok {
			return fmt.Errorf("%s route not found: %s", pointer.name, pointer.route)
		}
		if err := routeMatchesLane(lane, route); err != nil {
			return fmt.Errorf("%s %s: %w", pointer.name, pointer.route, err)
		}
	}
	return nil
}

func routeMatchesLane(lane Lane, route Route) error {
	switch {
	case route.LaneID != lane.ID:
		return errors.New("lane_id mismatch")
	case route.Surface != lane.Surface:
		return errors.New("surface mismatch")
	case route.Capabilities != lane.Capabilities:
		return errors.New("capabilities mismatch")
	case route.Credential.Mode != lane.Credential.Mode:
		return errors.New("credential mode mismatch")
	}
	return nil
}

func validateCapabilities(c Capabilities) error {
	if c.Translation && c.StructuredOutput != JSONSchema {
		return errors.New("translation lanes require json_schema structured output")
	}
	return nil
}

func overlap(a, b []FailureClass) bool {
	return slices.ContainsFunc(a, func(class FailureClass) bool { return slices.Contains(b, class) })
}

func validateCredentialPolicy(p CredentialPolicy) error {
	if overlap(p.FallbackEligible, p.NeverFallback) {
		return errors.New("credential fallback class sets overlap")
	}
	return nil
}

func validateRollout(r Rollout) error {
	if r.Percent < 0 || r.Percent > 100 {
		return errors.New("rollout percent must be within 0 and 100")
	}
	switch r.Stage {
	case StageActive:
		if r.Percent != 100 {
			return errors.New("active rollout stage must use percent 100")
		}
	case StageShadow, StageDisabled:
		if r.Percent != 0 {
			return errors.New("shadow and disabled rollout stages must use percent 0")
		}
	case StageCanary:
	}
	return nil
}

func validDigest(digest string) bool {
	hex, ok := strings.CutPrefix(digest, digestPrefix)
	if !ok || len(hex) != digestHexLen {
		return false
	}
	return !strings.ContainsFunc(hex, func(r rune) bool { return (r < '0' || r > '9') && (r < 'a' || r > 'f') })
}

func validateRoute(c Config, id string, route Route) error {
	lane, ok := c.Lanes[route.LaneID]
	switch {
	case route.ID != id || id == "":
		return errors.New("route id mismatch")
	case !ok:
		return fmt.Errorf("unknown lane: %s", route.LaneID)
	case route.Primary.Provider == "" || route.Primary.Model == "":
		return errors.New("primary provider and model are required")
	case route.RequestMs <= 0 || route.MaxAttempts < 1:
		return errors.New("request_ms must be positive and max_attempts at least 1")
	case route.OutputBudget < 0 || route.OutputBudget > maxOutputBudget:
		return errors.New("output budget must be between 1 and 8192, or absent")
	case overlap(route.Fallback.FallbackOn, route.Fallback.NeverFallbackOn):
		return errors.New("fallback_on and never_fallback_on overlap")
	case !validDigest(route.ContentDigest):
		return errors.New("content digest must be sha256:<64 hex>")
	}
	for _, ref := range route.Fallbacks {
		if ref.Provider == "" || ref.Model == "" {
			return errors.New("fallback provider and model are required")
		}
	}
	if err := errors.Join(
		validateCapabilities(route.Capabilities), validateCredentialPolicy(route.Credential), validateRollout(route.Rollout),
	); err != nil {
		return err
	}
	if lane.Traits.Dream {
		return validateDreamRoute(c.PT, route)
	}
	if route.DreamMode != DreamNone {
		return errors.New("only a Dream lane may carry a Dream capacity mode")
	}
	return validateReservedGeneration(c.PT, route)
}

// validateDreamRoute is dream_lanes.validate_dream_route: Dream is pinned to its model on
// reserved capacity, with one attempt and no fallback of any kind.
func validateDreamRoute(pt PTPolicy, route Route) error {
	pinned := route.Primary == ProviderRef{Provider: gemini, Model: pt.DreamModel} &&
		len(route.Fallbacks) == 0 &&
		len(route.Fallback.FallbackOn) == 0 &&
		route.Credential.Mode == OmiPaid &&
		len(route.Credential.FallbackEligible) == 0 &&
		route.ReservedCapacityOnly &&
		route.DreamMode == DreamReserved &&
		route.Location == pt.DreamLocation &&
		route.MaxAttempts == 1
	if !pinned {
		return errors.New("a Dream route must be pinned and reserved, with one attempt and no fallback")
	}
	return nil
}

func isGeminiRef(ref ProviderRef) bool {
	model := strings.TrimPrefix(strings.ToLower(ref.Model), "google/")
	return ref.Provider == gemini || strings.HasPrefix(model, "gemini")
}

// validateReservedGeneration is config_loader._validate_reserved_generation_routes: a
// company-paid route may name Gemini only as its primary, only for a declared anchor, only
// on reserved capacity, and only with Luna as its first fallback.
func validateReservedGeneration(pt PTPolicy, route Route) error {
	if route.Credential.Mode == BYOK || route.Surface == OpenAIEmbeddings {
		return nil
	}
	for index, ref := range route.Refs() {
		if !isGeminiRef(ref) {
			continue
		}
		_, anchor := pt.Anchors[ref.Model]
		if index != 0 || ref.Provider != gemini || !anchor || !route.ReservedCapacityOnly {
			return errors.New("company-paid Gemini requires reserved capacity only")
		}
		luna := len(route.Fallbacks) > 0 && route.Fallbacks[0] == pt.LunaFallback &&
			slices.Contains(route.Fallback.FallbackOn, ReservedCapacityUnavailable) &&
			slices.Contains(route.Credential.FallbackEligible, ReservedCapacityUnavailable)
		if !luna {
			return errors.New("reserved Gemini requires Luna fallback")
		}
	}
	return nil
}

func validateCache(c CachePolicies) error {
	tables := []CacheTable{c.Global}
	for provider, table := range c.Providers {
		if provider == "" {
			return errors.New("provider name is required")
		}
		tables = append(tables, table)
	}
	for _, table := range tables {
		seen := map[string]bool{}
		for _, entry := range table.Prefixes {
			if seen[entry.Prefix] {
				return errors.New("duplicate cache prefix")
			}
			seen[entry.Prefix] = true
			if entry.Prefix == "" {
				return errors.New("an empty prefix would match every lane")
			}
		}
	}
	return nil
}

func validRate(rate Rate, limit int64) bool {
	return !rate.Known || (rate.MicroUSD >= 0 && rate.MicroUSD <= limit)
}

func validateRateCard(card RateCard) error {
	if card.ID == "" || card.Model == "" || card.Provider == "" ||
		card.Provider != strings.ToLower(strings.TrimSpace(card.Provider)) {
		return errors.New("id, lower-case provider and model are required")
	}
	rates := []Rate{
		{card.Input, true}, {card.CachedInput, true}, {card.Output, true}, card.CacheWrite, card.CacheWrite1h, card.AudioInput,
		card.LongContextInput, card.LongContextCachedInput, card.LongContextOutput,
		card.LongContextCacheWrite, card.LongContextWrite1h,
	}
	for _, rate := range rates {
		if !validRate(rate, maxRateMicroUSD) {
			return errors.New("rate out of range")
		}
	}
	if !validRate(card.CacheStorage, maxStorageRateMicroUSD) {
		return errors.New("cache storage rate out of range")
	}
	// Tier switches all three prices at once. Missing values would bill as zero.
	tier := card.LongContextThreshold.Known
	if tier != card.LongContextInput.Known || tier != card.LongContextCachedInput.Known || tier != card.LongContextOutput.Known ||
		(!tier && (card.LongContextCacheWrite.Known || card.LongContextWrite1h.Known)) {
		return errors.New("incomplete long-context tier")
	}
	if card.LongContextThreshold.Known && card.LongContextThreshold.MicroUSD < 0 {
		return errors.New("long-context threshold must not be negative")
	}
	return nil
}

func validateRateCards(cards []RateCard, images []ImageRateCard) error {
	ids := map[string]bool{}
	type dated struct {
		provider, model string
		day             int64
	}
	seen := map[dated]bool{}
	for _, card := range cards {
		if err := validateRateCard(card); err != nil {
			return fmt.Errorf("rate card %s: %w", card.ID, err)
		}
		key := dated{card.Provider, card.Model, card.EffectiveFrom.Unix()}
		if ids[card.ID] || seen[key] {
			return fmt.Errorf("duplicate rate card: %s", card.ID)
		}
		ids[card.ID], seen[key] = true, true
	}
	type sized struct{ provider, model, size, quality string }
	seenImages := map[sized]bool{}
	for _, card := range images {
		key := sized{card.Provider, card.Model, card.Size, card.Quality}
		if card.ID == "" || card.Provider == "" || card.Model == "" || card.Size == "" || card.Quality == "" || card.MicroUSDPerImage < 0 || card.MicroUSDPerImage > maxRateMicroUSD || seenImages[key] {
			return fmt.Errorf("invalid or duplicate image rate card: %s", card.ID)
		}
		seenImages[key] = true
	}
	return nil
}

func validatePT(pt PTPolicy) error {
	_, defaultKnown := pt.InactiveDestinations[pt.DefaultInactiveLane]
	switch {
	case pt.CurrentModel == "" || pt.TargetModel == "" || pt.LunaModel == "" || pt.DreamModel == "":
		return errors.New("reserved-capacity policy: model names are required")
	case pt.LunaFallback.Provider == "" || pt.LunaFallback.Model != pt.LunaModel:
		return errors.New("reserved-capacity policy: Luna fallback must name the Luna model")
	case !slices.Contains(pt.ReservationModels, pt.CurrentModel) || !slices.Contains(pt.ReservationModels, pt.TargetModel):
		return errors.New("reserved-capacity policy: both orders must be declared reservations")
	case !slices.Contains(pt.PinModels, pt.CurrentModel) || !slices.Contains(pt.PinModels, pt.TargetModel):
		return errors.New("reserved-capacity policy: both orders must be pinnable")
	case len(pt.Anchors) == 0 || !defaultKnown:
		return errors.New("reserved-capacity policy: anchors and the default inactive destination are required")
	}
	for lane, action := range pt.InactiveDestinations {
		if action != PTLuna && action != PTRefuse {
			return fmt.Errorf("reserved-capacity policy: inactive destination for %s must be luna or refuse", lane)
		}
	}
	return nil
}
