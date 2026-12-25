package rules

import (
	"strings"
	"testing"
)

func TestFixtureConfigIsValid(t *testing.T) {
	if err := ValidateConfig(testConfig()); err != nil {
		t.Fatalf("the fixture must be valid: %v", err)
	}
}

func setRoute(c Config, id string, change func(*Route)) {
	route := c.Routes[id]
	change(&route)
	c.Routes[id] = route
}

func setChatLane(c Config, change func(*Lane)) {
	lane := c.Lanes[chatLane]
	change(&lane)
	c.Lanes[chatLane] = lane
}

func TestValidateConfigRefuses(t *testing.T) {
	cases := []struct {
		name   string
		damage func(c *Config)
		want   string
	}{
		{"a lane whose active route does not exist", func(c *Config) {
			setChatLane(*c, func(l *Lane) { l.ActiveRoute = "route.missing" })
		}, "active_route route not found"},
		{"a lane pointing at another lane's route", func(c *Config) {
			setChatLane(*c, func(l *Lane) { l.LastKnownGood = desktopID })
		}, "lane_id mismatch"},
		{"a route whose capabilities differ from its lane's", func(c *Config) {
			setRoute(*c, lkgID, func(r *Route) { r.Capabilities.Tools = false })
		}, "capabilities mismatch"},
		{"a route whose surface differs from its lane's", func(c *Config) {
			setRoute(*c, lkgID, func(r *Route) { r.Surface = OpenAIEmbeddings })
		}, "surface mismatch"},
		{"a route whose credential mode differs from its lane's", func(c *Config) {
			setRoute(*c, lkgID, func(r *Route) { r.Credential.Mode = BYOK })
		}, "credential mode mismatch"},
		{"a lane id that is not an auto lane", func(c *Config) {
			lane := c.Lanes[chatLane]
			lane.ID = "gpt-6-luna"
			c.Lanes["gpt-6-luna"] = lane
		}, "lane id must match"},
		{"a route for a lane that does not exist", func(c *Config) {
			c.Routes["route.orphan"] = testRoute("route.orphan", "omi:auto:nope", luna())
		}, "unknown lane"},
		{"a failure class in both fallback lists", func(c *Config) {
			setRoute(*c, lkgID, func(r *Route) { r.Fallback.NeverFallbackOn = append(r.Fallback.NeverFallbackOn, TimeoutBeforeOutput) })
		}, "fallback_on and never_fallback_on overlap"},
		{"a failure class in both credential lists", func(c *Config) {
			setChatLane(*c, func(l *Lane) { l.Credential.NeverFallback = append(l.Credential.NeverFallback, TimeoutBeforeOutput) })
		}, "credential fallback class sets overlap"},
		{"an active route below full traffic", func(c *Config) {
			setRoute(*c, lkgID, func(r *Route) { r.Rollout.Percent = 50 })
		}, "active rollout stage must use percent 100"},
		{"a shadow route with traffic", func(c *Config) {
			setRoute(*c, lkgID, func(r *Route) { r.Rollout = Rollout{Stage: StageShadow, Percent: 1} })
		}, "shadow and disabled rollout stages must use percent 0"},
		{"a route with no timeout", func(c *Config) {
			setRoute(*c, lkgID, func(r *Route) { r.RequestMs = 0 })
		}, "request_ms must be positive"},
		{"an output budget above the cap", func(c *Config) {
			setRoute(*c, lkgID, func(r *Route) { r.OutputBudget = 8193 })
		}, "output budget"},
		{"a malformed content digest", func(c *Config) {
			setRoute(*c, lkgID, func(r *Route) { r.ContentDigest = "sha256:abc" })
		}, "content digest"},
		{"a translation lane without json_schema output", func(c *Config) {
			setChatLane(*c, func(l *Lane) { l.Capabilities.Translation, l.Capabilities.StructuredOutput = true, JSONObject })
		}, "translation lanes require json_schema"},
		{"a Dream route with a fallback provider", func(c *Config) {
			setRoute(*c, dreamID, func(r *Route) { r.Fallbacks = []ProviderRef{luna()} })
		}, "a Dream route must be pinned"},
		{"a Dream route that may retry", func(c *Config) {
			setRoute(*c, dreamID, func(r *Route) { r.MaxAttempts = 2 })
		}, "a Dream route must be pinned"},
		{"a Dream route outside its location", func(c *Config) {
			setRoute(*c, dreamID, func(r *Route) { r.Location = "us-central1" })
		}, "a Dream route must be pinned"},
		{"a Dream capacity mode on another lane", func(c *Config) {
			setRoute(*c, lkgID, func(r *Route) { r.DreamMode = DreamOnDemand })
		}, "only a Dream lane"},
		{"company-paid Gemini on pay-as-you-go capacity", func(c *Config) {
			setRoute(*c, desktopID, func(r *Route) { r.ReservedCapacityOnly = false })
		}, "reserved capacity only"},
		{"company-paid Gemini as a fallback provider", func(c *Config) {
			setRoute(*c, lkgID, func(r *Route) { r.Fallbacks = []ProviderRef{{Provider: gemini, Model: oldFlash}} })
		}, "reserved capacity only"},
		{"company-paid Gemini for a model that is not an anchor", func(c *Config) {
			setRoute(*c, desktopID, func(r *Route) { r.Primary.Model = "gemini-2.5-pro" })
		}, "reserved capacity only"},
		{"reserved Gemini without Luna as its first fallback", func(c *Config) {
			setRoute(*c, desktopID, func(r *Route) { r.Fallbacks = nil })
		}, "requires Luna fallback"},
		{"reserved Gemini that may not fall back on unavailable capacity", func(c *Config) {
			setRoute(*c, desktopID, func(r *Route) { r.Fallback.FallbackOn = retryClasses() })
		}, "requires Luna fallback"},
		{"a cache prefix that matches every lane", func(c *Config) {
			c.Cache.Global.Prefixes = append(c.Cache.Global.Prefixes, CacheEntry{Mode: CacheOff})
		}, "empty prefix"},
		{"a rate large enough to overflow the cost arithmetic", func(c *Config) {
			c.RateCards[0].Output = maxRateMicroUSD + 1
		}, "rate out of range"},
		{"a negative rate", func(c *Config) { c.RateCards[0].Input = -1 }, "rate out of range"},
		{"two cards for one model starting the same day", func(c *Config) {
			c.RateCards[1].EffectiveFrom = c.RateCards[0].EffectiveFrom
		}, "duplicate rate card"},
		{"a reserved-capacity policy whose Luna fallback names another model", func(c *Config) {
			c.PT.LunaFallback.Model = "gpt-5-nano"
		}, "Luna fallback"},
		{"an inactive destination that would use shared Gemini", func(c *Config) {
			c.PT.InactiveDestinations["macos_tasks"] = PTShared
		}, "must be luna or refuse"},
		{"a reserved-capacity policy with no default destination", func(c *Config) {
			c.PT.DefaultInactiveLane = "nowhere"
		}, "default inactive destination"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			config := testConfig()
			tc.damage(&config)
			err := ValidateConfig(config)
			if err == nil || !strings.Contains(err.Error(), tc.want) {
				t.Errorf("ValidateConfig = %v, want an error containing %q", err, tc.want)
			}
		})
	}
}

func TestPricingAndCacheConfigCannotSilentlyLoseMeaning(t *testing.T) {
	for _, change := range []func(*Config){
		func(c *Config) { c.RateCards[1].LongContextOutput = Rate{} },
		func(c *Config) { c.RateCards[0].AudioInput = Rate{Known: true, MicroUSD: -1} },
		func(c *Config) { c.ImageRateCards[0].Size = "" },
		func(c *Config) {
			c.Cache.Global.Prefixes = []CacheEntry{{Prefix: "a", Mode: CacheOff}, {Prefix: "a", Mode: CacheImplicit}}
		},
	} {
		c := testConfig()
		change(&c)
		if ValidateConfig(c) == nil {
			t.Fatal("accepted incomplete or ambiguous config")
		}
	}
}

func TestUnknownAttemptPhaseStopsFallback(t *testing.T) {
	c := testConfig()
	r := testResolved()
	if NextStep(c.PT, r, r.Active, Attempt{Class: TimeoutBeforeOutput}) != StepFail {
		t.Fatal("unknown output state permitted fallback")
	}
}
