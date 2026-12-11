package authsession

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

// UnitName is the unit's name: its directory under internal/api and its metric label.
const UnitName = "authsession"

// maxFormBytes bounds the three form bodies. The largest real one is Apple's callback, whose
// user field is a short JSON object.
const maxFormBytes = 64 << 10

// Unit returns the unit: its five routes and every reason it can record. Building it does
// no I/O. With a missing port (Ports.Validate) it has no routes, and nothing mounts.
func Unit(p Ports) apix.Unit {
	if p.Validate() != nil {
		return apix.Unit{Name: UnitName}
	}
	return apix.Unit{Name: UnitName, Routes: routes(unit{p: p}), Reasons: Reasons()}
}

// policy is the policy of every route here: public, no tenant, so no deletion gate. Four of
// the five have no manifest entry (backend/route_policy_legacy_missing_routes.txt:98-99,
// 350-351); this is where their policy is first stated. The fifth matches
// backend/route_policy_manifest.yaml:3657-3679. Python applies no rate limit to any of them.
func policy(maxBody int64, headers ...string) apix.Policy {
	return apix.Policy{
		// Authorization and callback GETs also change session state.
		Effect:       apix.EffectMutation,
		Auth:         []apix.AuthClass{apix.AuthNone},
		Deletion:     apix.GateNone,
		RateLimit:    apix.NoRateLimit(),
		Timeout:      apix.TimeoutDefault,
		MaxBodyBytes: maxBody,
		Surface:      apix.SurfaceFirstPartyApp,
		DataDomain:   apix.DomainAuth,
		Headers:      headers,
	}
}

// routes is one Route per Python route, method and pattern byte for byte.
func routes(u unit) []apix.Route {
	return []apix.Route{
		{
			Method: "GET", Pattern: "/v1/auth/authorize",
			Policy: policy(apix.BodyNone, "accept"),
			Handle: apix.Typed(decodeAuthorize, u.authorize, encodeRedirect),
		},
		{
			Method: "GET", Pattern: "/v1/auth/callback/google",
			Policy: policy(apix.BodyNone),
			Handle: apix.Typed(decodeGoogleCallback, u.callback, encodePage),
		},
		{
			Method: "POST", Pattern: "/v1/auth/callback/apple",
			Policy: policy(maxFormBytes, "content-type"),
			Handle: apix.Typed(decodeAppleCallback, u.callback, encodePage),
		},
		{
			Method: "POST", Pattern: "/v1/auth/token",
			Policy: policy(maxFormBytes, "content-type"),
			Handle: apix.Typed(decodeToken, u.token, encodeToken),
		},
		{
			Method: "POST", Pattern: "/v1/auth/local-dev/custom-token",
			Policy: policy(maxFormBytes, "content-type"),
			Handle: apix.Typed(decodeLocalDev, u.localDev, encodeLocalDev),
		},
	}
}
