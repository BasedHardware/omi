package syncreceipts

import (
	"context"
	"crypto"
	"encoding/hex"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Gate answers a reliability experiment per account from the Omi flag store, as Python's
// config/reliability_experiments.enabled does through utils/omi_flags.resolve: the rule for
// the key is evaluated with no platform and the PostHog SHA-1 bucket. No rule, no snapshot,
// an unauthenticated call or a build without SHA-1 reads as off.
type Gate struct {
	// Snapshot is edgestore.Flags.Snapshot: the held rules, refreshed on their cadence.
	Snapshot func(context.Context, apix.Call) rules.FlagSnapshot
}

var _ api.Experiments = Gate{}

// Enabled reports whether the key's rule admits the caller's account.
func (g Gate) Enabled(ctx context.Context, c apix.Call, key string) bool {
	uid := c.Tenant()
	if g.Snapshot == nil || uid == "" || !rolloutHash.Available() {
		return false
	}
	for _, rule := range g.Snapshot(ctx, c).Rules {
		if rule.Key == key {
			return rules.Evaluate(rule, uid, "", rolloutBucket(key, uid)).Enabled
		}
	}
	return false
}

// Bucketing, not security: PostHog's SHA-1 formula (utils/omi_flags.py rollout_hash), linked
// by the HTTP stack, so an account keeps its cohort across Python and Go.
const rolloutHash = crypto.SHA1

func rolloutBucket(key, uid string) float64 {
	h := rolloutHash.New()
	_, _ = h.Write([]byte(key + "." + uid))
	return rules.RolloutBucket(hex.EncodeToString(h.Sum(nil))[:15])
}
