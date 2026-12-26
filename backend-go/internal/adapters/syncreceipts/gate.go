package syncreceipts

import (
	"context"
	"crypto"
	"encoding/hex"
	"time"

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
	return enabled(g.Snapshot(ctx, c), uid, key)
}

// FreshPayload is the payload of the key's rule when it admits the caller's account. A snapshot
// the store has not confirmed within maxAge reads as off.
func (g Gate) FreshPayload(ctx context.Context, c apix.Call, key string, maxAge time.Duration) (string, bool) {
	uid := c.Tenant()
	if g.Snapshot == nil || uid == "" || !rolloutHash.Available() {
		return "", false
	}
	return WorkerPayload(g.Snapshot(ctx, c), uid, key, maxAge)
}

// WorkerPayload evaluates the same age and account rules for a background delivery.
func WorkerPayload(snapshot rules.FlagSnapshot, uid, key string, maxAge time.Duration) (string, bool) {
	if uid == "" || !rolloutHash.Available() || snapshot.Age > maxAge {
		return "", false
	}
	resolved := resolve(snapshot, uid, key)
	return resolved.Payload, resolved.Enabled
}

// LongPollEnabled checks the worker's owner against the same rule as apid.
func LongPollEnabled(snapshot rules.FlagSnapshot, uid string) bool {
	return uid != "" && rolloutHash.Available() && enabled(snapshot, uid, api.ReceiptLongPoll)
}

func enabled(snapshot rules.FlagSnapshot, uid, key string) bool {
	return resolve(snapshot, uid, key).Enabled
}

func resolve(snapshot rules.FlagSnapshot, uid, key string) rules.Resolved {
	for _, rule := range snapshot.Rules {
		if rule.Key == key {
			return rules.Evaluate(rule, uid, "", rolloutBucket(key, uid))
		}
	}
	return rules.Resolved{}
}

// Bucketing, not security: PostHog's SHA-1 formula (utils/omi_flags.py rollout_hash), linked
// by the HTTP stack, so an account keeps its cohort across Python and Go.
const rolloutHash = crypto.SHA1

func rolloutBucket(key, uid string) float64 {
	h := rolloutHash.New()
	_, _ = h.Write([]byte(key + "." + uid))
	return rules.RolloutBucket(hex.EncodeToString(h.Sum(nil))[:15])
}
