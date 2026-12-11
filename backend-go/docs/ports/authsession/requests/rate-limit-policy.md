# Request: decide a rate limit for the four sign-in routes

To: `gp-00-captain`. From: `gp-15-authsession`.

**What.** A decision, then a `Policy.RateLimit` for `GET /v1/auth/authorize`,
`GET /v1/auth/callback/google`, `POST /v1/auth/callback/apple` and `POST /v1/auth/token`.

**Why.** Python applies none, and the four routes have no manifest entry, so the Go policy
states `apix.NoRateLimit()` to match. Each authorize request writes one Redis key that lives
300 s, and each callback makes one outbound provider call, on routes that take no
credential. A per-address limit (`apix.SubjectIP`) is the obvious shape. It is a departure
that changes who gets a 429, so it is the captain's to choose and to give an `expect_go`
case; this lane did not add it.

**Proposed.** `RateLimit{Name: "auth:authorize", Subject: apix.SubjectIP, Max: 30, Window: time.Minute, Outage: apix.OutageAllow}`
on authorize, and the same shape with its own name on token. The numbers are placeholders:
they need the production request rate per address, which this lane cannot read.
