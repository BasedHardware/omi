package main

import (
	"errors"
	"fmt"
	"math"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

// boostExempt is _BOOST_EXEMPT_DEFAULT in backend/utils/rate_limit_config.py: the policies
// RATE_LIMIT_BOOST never multiplies. The serving backend leaves RATE_LIMIT_BOOST_EXEMPT unset,
// so Python serves exactly this list. TestBoostExemptIsPythonsDefault fails when it changes.
var boostExempt = map[string]bool{
	"storefront:plans": true, "import:upload": true, "action_items:list": true,
	"action_items:list_hot_client": true, "static_map:get": true, "dev:memories": true,
	"dev:memories_write_burst": true, "dev:conversations": true, "dev:conversations_from_segments": true,
	"mcp:oauth_url_client": true, "mcp:oauth_url_client_global": true, "screen_task:gate": true,
	"screen_task:gate_daily": true, "users:budget_choice": true, "conversations:task-presence": true,
	"google_calendar:selection": true, "diagnostics:chunk-upload": true, "phone:verify": true,
	"conversations:historical_summary_open": true, "conversations:historical_summary_open_daily": true,
	"realtime:session": true, "connectors:synthesize": true, "knowledge_graph:extract": true,
	"apps:generate": true, "apps:generate_description": true, "apps:generate_description_emoji": true,
	"speech_profile:upload": true, "x:sync": true, "search:overview": true,
	"conversations:reprocess": true, "tools:search": true,
}

// maxBoost is the largest boost apid accepts (production runs 100). Python has no ceiling; apid
// refuses a larger one at startup, so no declared base limit can overflow
// (TestNoDeclaredLimitOverflowsAtTheBoostCeiling).
const maxBoost = 1e6

// boostFlag parses --rate-limit-boost: the incumbent's RATE_LIMIT_BOOST, as a typed value the
// deployment states (the chart's rateLimitBoost), never read from the environment. Python
// accepts any float; apid takes only a finite positive one.
func boostFlag(boost *float64) func(string) error {
	return func(value string) error {
		v, err := strconv.ParseFloat(value, 64)
		if *boost != 0 || err != nil || math.IsInf(v, 0) || math.IsNaN(v) || v <= 0 {
			return errors.New("invalid rate-limit boost")
		}
		if v > maxBoost {
			return fmt.Errorf("rate-limit boost %v is above apid's ceiling of %v", v, maxBoost)
		}
		*boost = v
		return nil
	}
}

// effectiveMax is the maximum a policy serves under the configured boost, as Python's
// get_effective_limit computes it. A zero boost is Python's default, 1.0.
func (b *batch) effectiveMax(limit apix.RateLimit) int64 {
	boost := b.boost
	// Hosted MCP shares counters with backend-integration, which runs at
	// Python's default boost. The wave gates reject overrides there.
	if boost == 0 || limit.Name == "mcp:read" || limit.Name == "mcp:sse" {
		boost = 1
	}
	return rules.EffectiveMax(limit.Max, boost, boostExempt[limit.Name])
}
