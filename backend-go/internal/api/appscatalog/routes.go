package appscatalog

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

// policy is the policy of a route of this unit. None has an entry in Python's route policy
// manifest, so each is first stated here, from the Python dependencies: a user route takes
// any signed-in user (get_current_user_uid, which also accepts the admin impersonation
// form) behind the account-deletion gate; a public route takes no credentials. No route
// has a rate limit or a body, and all run under the default deadline.
func policy(user bool, effect apix.Effect, headers ...string) apix.Policy {
	p := apix.Policy{
		Effect: effect,
		Auth:   []apix.AuthClass{apix.AuthNone}, Deletion: apix.GateNone, RateLimit: apix.NoRateLimit(),
		Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone, Surface: apix.SurfaceFirstPartyApp,
		DataDomain: apix.DomainApps, Headers: headers,
	}
	if user {
		p.Auth, p.Deletion = []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, apix.GateEnforced
	}
	return p
}

// Routes are the unit's fifteen routes: the read routes of backend/routers/apps.py, with
// Python's method and pattern byte for byte.
func (s *Service) Routes() []apix.Route {
	user, public := policy(true, apix.EffectPureRead), policy(false, apix.EffectPureRead)
	cachedUser, cachedPublic := policy(true, apix.EffectReadWithCache), policy(false, apix.EffectReadWithCache)
	userLinks := policy(true, apix.EffectReadWithCache, headerPlatform, headerBuild)
	publicLinks := policy(false, apix.EffectReadWithCache, headerPlatform, headerBuild)
	cachedPublic.OptionalFirebaseAudience = true
	publicLinks.OptionalFirebaseAudience = true
	reviews := public
	reviews.OptionalFirebaseAudience = true
	deprecated := public
	deprecated.Deprecated = true
	get := func(pattern string, p apix.Policy, handle apix.HandlerFunc) apix.Route {
		return apix.Route{Method: "GET", Pattern: pattern, Policy: p, Handle: handle}
	}
	return []apix.Route{
		get("/v1/apps", userLinks, apix.Typed(decodeList(true), s.mine, encodeList)),
		get("/v1/apps/enabled", user, apix.Typed(decodeNothing, s.Enabled, encodeIDs)),
		get("/v2/apps", cachedPublic, apix.Typed(decodeCatalog, s.catalog, encodeCatalog)),
		get("/v2/apps/capability/{capability_id}/grouped", cachedPublic, apix.Typed(decodeGrouped, s.grouped, encodeCatalog)),
		get("/v2/apps/search", cachedUser, apix.Typed(decodeSearch, s.search, encodeSearch)),
		get("/v1/approved-apps", publicLinks, apix.Typed(decodeList(false), s.approved, encodeList)),
		get("/v1/apps/popular", userLinks, apix.Typed(decodeClient, s.popular, encodeList)),
		get("/v1/apps/{app_id}", userLinks, apix.Typed(decodeDetail, s.detail, encodeDetail)),
		get("/v1/app-categories", public, apix.Typed(decodeNothing, fixed(Categories), encodeOptions)),
		get("/v1/apps/{app_id}/reviews", reviews, apix.Typed(decodeAppID, s.Reviews, encodeReviews)),
		get("/v1/app/proactive-notification-scopes", public, apix.Typed(decodeNothing, fixed(NotificationScopes), encodeOptions)),
		get("/v1/app-capabilities", public, apix.Typed(decodeNothing, fixed(capabilities), encodeCapabilities)),
		get("/v1/app/payment-plans", deprecated, apix.Typed(decodeNothing, fixed(paymentPlans), encodeOptions)),
		get("/v1/app/plans", user, apix.Typed(decodeNothing, s.Plans, encodeOptions)),
		get("/v1/apps/tester/check", user, apix.Typed(decodeNothing, s.TesterCheck, encodeTester)),
	}
}
