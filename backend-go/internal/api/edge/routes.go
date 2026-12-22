package edge

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// outcomeBodyLimit bounds the one body this unit reads. A valid outcome is under 200 bytes.
const outcomeBodyLimit = 64 << 10

// routes lists one apix.Route per Python route, each with its full policy. Method and
// Pattern are Python's, byte for byte. The policy of a route with a manifest entry follows
// what the Python dependency does; DESIGN.md names the four routes whose policy is first
// stated here.
func routes(h handlers) []apix.Route {
	health := apix.Typed(decodeNothing, h.health, encodeHealth)
	retired := apix.Typed(decodeNothing, h.retired, encodeNothing)
	deprecated := true
	staticMap := user(apix.DomainConversations, false, staticMapLimit())
	staticMap.Effect = apix.EffectReadWithCache
	return []apix.Route{
		// routers/other.py:8: one Python decorator, two methods.
		{Method: "GET", Pattern: "/v1/health", Policy: public(apix.SurfaceMonitoring, apix.DomainMetrics), Handle: health},
		{Method: "HEAD", Pattern: "/v1/health", Policy: public(apix.SurfaceMonitoring, apix.DomainMetrics), Handle: health},
		// routers/static_map.py:31.
		{
			Method: "GET", Pattern: "/v1/static-map",
			Policy: staticMap,
			Handle: apix.Typed(decodeMap, h.staticMap, encodeMap),
		},
		// routers/metrics.py:12: the bearer secret is the route's own verifier.
		{
			Method: "GET", Pattern: "/metrics", Policy: metricsPolicy(),
			Handle: apix.Typed(decodeNothing, h.metrics, encodeMetrics),
			Verify: metricsVerifier(h.p.Config.MetricsSecret),
		},
		// routers/retired_app_client_contracts.py:33-114: eight 410 boundaries. The bodies
		// of the POST routes are never read, as in Python.
		{
			Method: "GET", Pattern: "/v1/jit/knowledge-ledger/prompt-snapshot",
			Policy: user(apix.DomainUserProfile, deprecated, apix.NoRateLimit()), Handle: retired,
		},
		{
			Method: "GET", Pattern: "/v1/jit/knowledge-ledger/mirror-snapshot",
			Policy: user(apix.DomainMemories, deprecated, apix.NoRateLimit()),
			Handle: apix.Typed(decodeMirrorSnapshot, h.retired, encodeNothing),
		},
		{
			Method: "GET", Pattern: "/v1/jit/rollout-decision",
			Policy: user(apix.DomainUserProfile, deprecated, apix.NoRateLimit()), Handle: retired,
		},
		{
			Method: "GET", Pattern: "/v1/jit/trigger-snapshot",
			Policy: user(apix.DomainMemories, deprecated, apix.NoRateLimit()), Handle: retired,
		},
		{
			Method: "POST", Pattern: "/v1/jit/trigger-feedback",
			Policy: user(apix.DomainMemories, deprecated, apix.NoRateLimit()), Handle: retired,
		},
		{
			Method: "POST", Pattern: "/v1/jit/proactivity/reservations",
			Policy: user(apix.DomainMemories, deprecated, apix.NoRateLimit()), Handle: retired,
		},
		{
			Method: "POST", Pattern: "/v3/memories/{memory_id}/use",
			Policy: user(apix.DomainMemories, deprecated, apix.NoRateLimit()), Handle: retired,
		},
		{
			Method: "GET", Pattern: "/v1/frame-requests/temporary/{request_id}/image",
			Policy: user(apix.DomainUserProfile, deprecated, apix.NoRateLimit()),
			Handle: apix.Typed(decodeFrameImage, h.retired, encodeNothing),
		},
		// routers/proactivity.py:29-54: compatibility stubs.
		{
			Method: "GET", Pattern: "/v1/proactivity/feed",
			Policy: user(apix.DomainUserProfile, deprecated, proactivityLimit()),
			Handle: apix.Typed(decodeFeed, h.feed, encodeFeed),
		},
		{
			Method: "POST", Pattern: "/v1/proactivity/items/{item_id}/outcomes",
			Policy: outcomePolicy(),
			Handle: apix.Typed(decodeOutcome, h.outcome, encodeOutcome),
		},
		// routers/omi_flags.py:28.
		{
			Method: "GET", Pattern: "/v1/flags", Policy: flagsPolicy(),
			Handle: apix.Typed(decodeFlags, h.flags, encodeFlags),
		},
		// routers/trends.py:10.
		{
			Method: "GET", Pattern: "/v1/trends", Policy: trendsPolicy(),
			Handle: apix.Typed(decodeNothing, h.trends, encodeTrends),
		},
	}
}

// user is the policy of a first-party app route: a Firebase user or the admin-key
// impersonation form (both are what Python's get_current_user_uid accepts), the
// account-deletion gate, the default deadline and no request body.
func user(domain apix.DataDomain, deprecated bool, limit apix.RateLimit) apix.Policy {
	policy := apix.FirstPartyReadPolicy(domain, []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, limit)
	policy.Deprecated = deprecated
	return policy
}

// public is the policy of a route with no caller identity: no credentials, no tenant, so
// no deletion gate. Python declares no limit on these routes.
func public(surface apix.Surface, domain apix.DataDomain) apix.Policy {
	return apix.Policy{
		Effect:       apix.EffectPureRead,
		Auth:         []apix.AuthClass{apix.AuthNone},
		Deletion:     apix.GateNone,
		RateLimit:    apix.NoRateLimit(),
		Timeout:      apix.TimeoutDefault,
		MaxBodyBytes: apix.BodyNone,
		Surface:      surface,
		DataDomain:   domain,
	}
}

func metricsPolicy() apix.Policy {
	policy := public(apix.SurfaceMonitoring, apix.DomainMetrics)
	policy.Auth = []apix.AuthClass{apix.AuthSignedToken}
	return policy
}

func trendsPolicy() apix.Policy {
	policy := public(apix.SurfaceSharedPublic, apix.DomainMemories)
	// The store refreshes the process's shared copy on the request path.
	policy.Effect = apix.EffectReadWithCache
	return policy
}

func outcomePolicy() apix.Policy {
	policy := user(apix.DomainUserProfile, true, proactivityLimit())
	policy.MaxBodyBytes = outcomeBodyLimit
	policy.JSONBody = true
	policy.Headers = []string{"Content-Type"}
	return policy
}

func flagsPolicy() apix.Policy {
	policy := user(apix.DomainUserProfile, false, apix.NoRateLimit())
	// Snapshot refreshes the process cache on the request path.
	policy.Effect = apix.EffectReadWithCache
	policy.Headers = []string{"X-App-Platform", "X-App-Build"}
	return policy
}

// staticMapLimit is Python's static_map:get: 240 requests per hour per account, served when
// the limiter is down (utils/rate_limit_config.py:210).
func staticMapLimit() apix.RateLimit {
	return apix.RateLimit{
		Name: "static_map:get", Subject: apix.SubjectUID, Max: 240, Window: time.Hour, Outage: apix.OutageAllow,
	}
}

// proactivityLimit is Python's proactivity:api: 120 requests per minute per account, shared
// by both stubs (utils/rate_limit_config.py:115).
func proactivityLimit() apix.RateLimit {
	return apix.RateLimit{
		Name: "proactivity:api", Subject: apix.SubjectUID, Max: 120, Window: time.Minute, Outage: apix.OutageAllow,
	}
}
