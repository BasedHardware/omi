package edge

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

// The unit's reasons: why a request ended as it did, beyond the shell's own. Each names one
// outcome a person on call can act on.
const (
	// ReasonFeatureRetired is the 410 every retired client contract answers.
	ReasonFeatureRetired apix.Reason = "feature_retired"
	// ReasonMapPinsMalformed is a pins parameter that cannot be parsed (400).
	ReasonMapPinsMalformed apix.Reason = "map_pins_malformed"
	// ReasonMapCacheHit and ReasonMapRendered are the two ways a map is served.
	ReasonMapCacheHit apix.Reason = "map_cache_hit"
	ReasonMapRendered apix.Reason = "map_rendered"
	// The reasons a map could not be rendered. Each is the same 502 to the client.
	ReasonMapLockUnavailable     apix.Reason = "map_lock_unavailable"
	ReasonMapLockTimeout         apix.Reason = "map_lock_timeout"
	ReasonMapKeyMissing          apix.Reason = "map_key_missing"
	ReasonMapPinsDoNotFit        apix.Reason = "map_pins_do_not_fit"
	ReasonMapProviderUnreachable apix.Reason = "map_provider_unreachable"
	ReasonMapProviderRejected    apix.Reason = "map_provider_rejected"
	ReasonMapProviderDegraded    apix.Reason = "map_provider_degraded"
	ReasonMapRenderInvalid       apix.Reason = "map_render_invalid"
	// The reasons a flags response carries no flags. Each is a 200 with a null version.
	ReasonFlagsUnconfigured apix.Reason = "flags_unconfigured"
	ReasonFlagsUnreadable   apix.Reason = "flags_unreadable"
	ReasonFlagsStale        apix.Reason = "flags_stale"
	// ReasonTrendsUnreadable is a trends read the store refused (500).
	ReasonTrendsUnreadable apix.Reason = "trends_unreadable"
	// ReasonMetricsUnreadable is a metrics registry that could not be gathered (500).
	ReasonMetricsUnreadable apix.Reason = "metrics_unreadable"
)

// Reasons lists every reason the unit can emit, each once.
func Reasons() []apix.Reason {
	return []apix.Reason{
		ReasonFeatureRetired, ReasonMapPinsMalformed, ReasonMapCacheHit, ReasonMapRendered,
		ReasonMapLockUnavailable, ReasonMapLockTimeout, ReasonMapKeyMissing, ReasonMapPinsDoNotFit, ReasonMapProviderUnreachable,
		ReasonMapProviderRejected, ReasonMapProviderDegraded, ReasonMapRenderInvalid,
		ReasonFlagsUnconfigured, ReasonFlagsUnreadable, ReasonFlagsStale,
		ReasonTrendsUnreadable, ReasonMetricsUnreadable,
	}
}
