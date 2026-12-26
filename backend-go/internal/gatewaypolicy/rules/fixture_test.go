package rules

import (
	"maps"
	"strings"
	"time"
)

// The fixture is a small, valid configuration: one chat lane with two routes, the Dream
// lane, and one reserved Gemini lane that falls back to Luna.

const (
	chatLane    = "omi:auto:chat"
	dreamLane   = "omi:auto:dream-reasoning"
	desktopLane = "omi:auto:desktop-flash"
	activeID    = "route.chat.2"
	lkgID       = "route.chat.1"
	dreamID     = "route.dream.1"
	desktopID   = "route.desktop.1"
	oldFlash    = "gemini-2.5-flash"
	newFlash    = "gemini-3.8-flash"
	lunaModel   = "gpt-6-luna"
)

func neverClasses() []FailureClass {
	return []FailureClass{
		BYOKAuth, BYOKQuota, BYOKRateLimit, BYOKUnsupportedProvider, MissingBYOKKey, CapabilityMismatch, InvalidConfig,
	}
}

func retryClasses() []FailureClass {
	return []FailureClass{TimeoutBeforeOutput, Provider429OmiPaid, Provider5xxOmiPaid}
}

func luna() ProviderRef {
	return ProviderRef{Provider: openAI, Model: lunaModel}
}

func testCapabilities() Capabilities {
	return Capabilities{TextInput: true, Streaming: true, StructuredOutput: JSONSchema, Tools: true}
}

func testRoute(id, lane string, primary ProviderRef, fallbacks ...ProviderRef) Route {
	return Route{
		ID: id, LaneID: lane, Surface: OpenAIChatCompletions, Primary: primary, Fallbacks: fallbacks,
		DreamMode: DreamNone, RequestMs: 30_000, MaxAttempts: 2, Capabilities: testCapabilities(),
		Rollout:       Rollout{Stage: StageActive, Percent: 100},
		Credential:    CredentialPolicy{Mode: OmiPaid, FallbackEligible: retryClasses(), NeverFallback: neverClasses()},
		Fallback:      FallbackPolicy{FallbackOn: retryClasses(), NeverFallbackOn: neverClasses()},
		ContentDigest: "sha256:" + strings.Repeat("0", 64),
	}
}

func testLane(id, active, lkg string) Lane {
	return Lane{
		ID: id, Surface: OpenAIChatCompletions, Capabilities: testCapabilities(),
		Credential:  CredentialPolicy{Mode: OmiPaid, FallbackEligible: retryClasses(), NeverFallback: neverClasses()},
		ActiveRoute: active, LastKnownGood: lkg,
		Traits: LaneTraits{FlexFirstTimeoutMs: 10_000, BackgroundFlexGate: FlexGateNone, BackgroundFlexReserveMs: 45_000},
	}
}

func testPT() PTPolicy {
	return PTPolicy{
		CurrentModel: oldFlash, TargetModel: newFlash, LunaModel: lunaModel, LunaFallback: luna(),
		DreamModel: newFlash, DreamLocation: "us",
		Anchors:             map[string]string{oldFlash: desktopLane},
		ReservationModels:   []string{oldFlash, newFlash},
		PinModels:           []string{oldFlash, "gemini-3.1-flash-lite", newFlash},
		DefaultInactiveLane: "desktop_other",
		InactiveDestinations: map[string]PTActionKind{
			"desktop_other": PTLuna, "macos_tasks": PTLuna, "macos_legacy_tasks": PTRefuse,
		},
	}
}

func testCards() []RateCard {
	return []RateCard{
		{
			ID: "openai.luna.old", Provider: openAI, Model: lunaModel,
			Input: 1_000_000, CachedInput: 100_000, Output: 4_000_000,
			CacheWrite: Rate{MicroUSD: 1_250_000, Known: true},
		},
		{
			ID: "openai.luna.new", Provider: openAI, Model: lunaModel,
			EffectiveFrom: time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC),
			Input:         2_000_000, CachedInput: 200_000, Output: 8_000_000,
			CacheWrite:             Rate{MicroUSD: 2_500_000, Known: true},
			LongContextThreshold:   Rate{MicroUSD: 100_000, Known: true},
			LongContextInput:       Rate{MicroUSD: 4_000_000, Known: true},
			LongContextCachedInput: Rate{MicroUSD: 400_000, Known: true},
			LongContextOutput:      Rate{MicroUSD: 12_000_000, Known: true},
		},
	}
}

func testConfig() Config {
	dream := testRoute(dreamID, dreamLane, ProviderRef{Provider: gemini, Model: newFlash})
	dream.ReservedCapacityOnly, dream.DreamMode, dream.Location, dream.MaxAttempts = true, DreamReserved, "us", 1
	dream.Fallback.FallbackOn, dream.Credential.FallbackEligible = nil, nil
	dreamLaneConfig := testLane(dreamLane, dreamID, dreamID)
	dreamLaneConfig.Traits.Dream = true

	desktop := testRoute(desktopID, desktopLane, ProviderRef{Provider: gemini, Model: oldFlash}, luna())
	desktop.ReservedCapacityOnly = true
	reserved := append(retryClasses(), ReservedCapacityUnavailable, ProviderInvalidRequest)
	desktop.Fallback.FallbackOn, desktop.Credential.FallbackEligible = reserved, reserved

	return Config{
		Lanes: map[string]Lane{
			chatLane:    testLane(chatLane, activeID, lkgID),
			dreamLane:   dreamLaneConfig,
			desktopLane: testLane(desktopLane, desktopID, desktopID),
		},
		Routes: map[string]Route{
			activeID:  testRoute(activeID, chatLane, ProviderRef{Provider: anthropic, Model: "claude-haiku-5-5"}, luna()),
			lkgID:     testRoute(lkgID, chatLane, luna()),
			dreamID:   dream,
			desktopID: desktop,
		},
		Cache: CachePolicies{
			Default: CacheImplicit,
			Global: CacheTable{
				Lanes:    map[string]CacheMode{chatLane: CacheExplicit},
				Prefixes: []CacheEntry{{Prefix: "omi:auto:desktop-", Mode: CacheImplicit}},
			},
			Providers: map[string]CacheTable{
				openAI: {Prefixes: []CacheEntry{{Prefix: "omi:auto:desktop-", Mode: CacheExplicit}}},
			},
		},
		RateCards: testCards(),
		ImageRateCards: []ImageRateCard{
			{ID: "openai.image.low", Provider: openAI, Model: "gpt-image-1", Size: "1024x1024", Quality: "low", MicroUSDPerImage: 11_000},
		},
		PT: testPT(),
	}
}

func testResolved() Resolved {
	c := testConfig()
	return Resolved{Lane: c.Lanes[chatLane], Active: c.Routes[activeID], LastKnownGood: c.Routes[lkgID]}
}

func chatBody(extra map[string]any) map[string]any {
	body := map[string]any{
		"model":    chatLane,
		"messages": []any{map[string]any{"role": "user", "content": "hello"}},
	}
	maps.Copy(body, extra)
	return body
}

// fakeDigest stands in for SHA-256: a rule that hashes must hash exactly this material.
func fakeDigest(material string) string {
	return "digest(" + material + ")"
}
