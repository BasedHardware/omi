package userstail

import (
	"context"
	"errors"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// UsageQuotaName is the read-only subset that serves GET /v1/users/me/usage-quota.
const UsageQuotaName = "usage-quota"

// byokRefusal is a usage-quota request carrying a BYOK key header. Python's BYOKMiddleware
// (backend/utils/byok.py BYOK_HEADERS) validates those keys and can answer "Free (BYOK)"
// or 403; apid validates none, so it refuses with 503 rather than answer wrongly. The URL
// map's header-presence guard keeps such requests on Python.
const byokRefusal = "byok_refusal"

// BYOKHeaders are the exact request headers Python's BYOKMiddleware reads. Any non-empty
// one changes Python's answer on this route.
func BYOKHeaders() []string {
	return []string{"X-BYOK-OpenAI", "X-BYOK-Anthropic", "X-BYOK-Gemini", "X-BYOK-OpenRouter", "X-BYOK-Deepgram"}
}

// UsageQuotaDeclaration lists the subset's route with no ports. It does no I/O.
func UsageQuotaDeclaration() apix.Unit { return usageQuota(nil, nil) }

// UsageQuotaUnit serves the desktop chat quota from q. refused runs once per request
// refused for a BYOK header.
func UsageQuotaUnit(q QuotaReader, refused func()) (apix.Unit, error) {
	if q == nil || refused == nil {
		return apix.Unit{}, errors.New("userstail: usage quota needs a reader and a refusal counter")
	}
	return usageQuota(q, refused), nil
}

func usageQuota(q QuotaReader, refused func()) apix.Unit {
	// The tail's own policy for the route, so the subset cannot drift from the full unit.
	tail := unit(Ports{}, audioRoutes{})
	r := tail.Routes[slices.IndexFunc(tail.Routes, func(r apix.Route) bool { return r.Pattern == "/v1/users/me/usage-quota" })]
	r.Policy.Headers = append(slices.Clone(r.Policy.Headers), BYOKHeaders()...)
	quota := quotaHandler(q)
	r.Handle = func(ctx context.Context, c call, in input) (output, error) {
		for _, h := range BYOKHeaders() {
			if in.Header(h) != "" {
				refused()
				return output{}, &apix.Error{Status: 503, Reason: byokRefusal, Detail: "BYOK requests are served by the Python backend"}
			}
		}
		return quota(ctx, c, in)
	}
	return apix.Unit{Name: UsageQuotaName, Reasons: append(slices.Clone(tail.Reasons), byokRefusal), Routes: []apix.Route{r}}
}
