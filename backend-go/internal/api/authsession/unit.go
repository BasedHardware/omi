package authsession

// UnitName is the unit's name: its directory under internal/api and its metric label.
const UnitName = "authsession"

// maxFormBytes bounds the three form bodies. The largest real one is Apple's callback, whose
// user field is a short JSON object.
const maxFormBytes = 64 << 10

// NewUnit returns the unit: its five routes and every reason it can record. Building it does
// no I/O. With a missing port it returns an error and nothing mounts.
func NewUnit(p Ports) (Unit, error) {
	if err := p.Validate(); err != nil {
		return Unit{}, err
	}
	return Unit{Name: UnitName, Routes: routes(unit{p: p}), Reasons: Reasons()}, nil
}

// policy is the policy of every route here. Four of the five have no manifest entry
// (backend/route_policy_legacy_missing_routes.txt:98-99, 350-351); this is where their policy
// is first stated. The fifth matches backend/route_policy_manifest.yaml:3657-3679.
func policy(maxBody int64, headers ...string) Policy {
	return Policy{
		Auth:         []string{"none"},
		RateLimit:    "none",
		Timeout:      "default",
		MaxBodyBytes: maxBody,
		Surface:      "first_party_app",
		DataDomain:   "auth",
		Deletion:     "none",
		Headers:      headers,
	}
}

// bodyNone is the body bound of a route that takes no body (apix.BodyNone).
const bodyNone = -1

// routes is one Route per Python route, method and pattern byte for byte.
func routes(u unit) []Route {
	return []Route{
		{
			Method: "GET", Pattern: "/v1/auth/authorize",
			Policy: policy(bodyNone, "accept", "cookie"),
			Handle: typed(decodeAuthorize, u.authorize, encodeRedirect),
		},
		{
			Method: "GET", Pattern: "/v1/auth/callback/google",
			Policy: policy(bodyNone),
			Handle: typed(decodeGoogleCallback, u.callback, encodePage),
		},
		{
			Method: "POST", Pattern: "/v1/auth/callback/apple",
			Policy: policy(maxFormBytes, "content-type"),
			Handle: typed(decodeAppleCallback, u.callback, encodePage),
		},
		{
			Method: "POST", Pattern: "/v1/auth/token",
			Policy: policy(maxFormBytes, "content-type"),
			Handle: typed(decodeToken, u.token, encodeToken),
		},
		{
			Method: "POST", Pattern: "/v1/auth/local-dev/custom-token",
			Policy: policy(maxFormBytes, "content-type"),
			Handle: typed(decodeLocalDev, u.localDev, encodeLocalDev),
		},
	}
}
