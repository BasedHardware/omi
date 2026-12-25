package edge

import (
	"crypto"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// The hashes live here because a rules package may not import crypto. Each rule takes the
// hash result as a value.

// The HTTP stack links the SHA-1 implementation into the standard hash registry.
// A build without it must withhold flags rather than assign different cohorts.
const rolloutHash = crypto.SHA1

// rolloutBucket is the account's position in a flag's rollout. It is bucketing, not
// security: it must equal PostHog's SHA-1 formula bit for bit so that a flag imported at
// the same percentage keeps the same accounts (utils/omi_flags.py:93-96).
func rolloutBucket(key, uid string) float64 {
	h := rolloutHash.New()
	_, _ = h.Write([]byte(key + "." + uid))
	return rules.RolloutBucket(hex.EncodeToString(h.Sum(nil))[:15])
}

// mapCacheKey names a rendered map in the shared cache (utils/static_map.py:318-319).
func mapCacheKey(payload string) string {
	sum := sha256.Sum256([]byte(payload))
	return "staticmap:" + hex.EncodeToString(sum[:])
}

// metricsVerifier authenticates GET /metrics as Python does (routers/metrics.py:12-18): an
// Authorization header of the form "Bearer <token>" whose token equals the configured
// secret, compared in constant time. With no secret configured every request is refused.
// A token Python's comparison cannot handle (non-ASCII) is a 401 too (departure E3).
func metricsVerifier(secret string) apix.SignedVerifier {
	return func(in apix.Input, _ time.Time) (apix.Principal, *apix.Error) {
		scheme, token, _ := strings.Cut(in.Header("Authorization"), " ")
		if !strings.EqualFold(scheme, "bearer") {
			token = ""
		}
		if secret == "" || subtle.ConstantTimeCompare([]byte(token), []byte(secret)) != 1 {
			return apix.Principal{}, &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: "Unauthorized"}
		}
		return apix.Principal{Class: apix.AuthSignedToken}, nil
	}
}
