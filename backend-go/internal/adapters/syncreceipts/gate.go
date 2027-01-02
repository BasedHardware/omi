package syncreceipts

import (
	"context"
	"crypto"
	"encoding/hex"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Gate answers a reliability experiment per account from the Omi flag store, as Python's
// config/reliability_experiments.enabled does through utils/omi_flags.resolve: the rule for
// the key is evaluated with no platform and the PostHog SHA-1 bucket. No rule, no snapshot,
// an unauthenticated call or a build without SHA-1 reads as off, except that a defaultOn key
// with no rule or no snapshot is on.
type Gate struct {
	// Snapshot is edgestore.Flags.Snapshot: the held rules, refreshed on their cadence.
	Snapshot func(context.Context, apix.Call) rules.FlagSnapshot
}

var _ api.Experiments = Gate{}

// defaultOn mirrors DEFAULT_ON in Python's config/reliability_experiments.py for the keys Go
// reads: released for everyone, so only a rule can turn them off.
func defaultOn(key string) bool {
	return key == "end_button_by_device" || key == "instant_live_text"
}

// Enabled reports whether the key's rule admits the caller's account.
func (g Gate) Enabled(ctx context.Context, c apix.Call, key string) bool {
	uid := c.Tenant()
	if uid == "" || !rolloutHash.Available() {
		return false
	}
	if g.Snapshot == nil {
		return defaultOn(key)
	}
	snapshot := g.Snapshot(ctx, c)
	if defaultOn(key) && !slices.ContainsFunc(snapshot.Rules, func(r rules.FlagRule) bool { return r.Key == key }) {
		return true
	}
	return enabled(snapshot, uid, key)
}

// FreshPayload is the payload of the key's rule when it admits the caller's account. A snapshot
// the store has not confirmed within maxAge reads as off.
func (g Gate) FreshPayload(ctx context.Context, c apix.Call, key string, maxAge time.Duration) (string, bool) {
	uid := c.Tenant()
	if g.Snapshot == nil || uid == "" || !rolloutHash.Available() {
		return "", false
	}
	snapshot := g.Snapshot(ctx, c)
	if snapshot.Age > maxAge {
		return "", false
	}
	resolved := resolve(snapshot, uid, key)
	return resolved.Payload, resolved.Enabled
}

// LongPollEnabled checks the worker's owner against the same rule as apid.
func LongPollEnabled(snapshot rules.FlagSnapshot, uid string) bool {
	return FlagEnabled(snapshot, uid, api.ReceiptLongPoll)
}

// FlagEnabled evaluates one flag for a worker's owner. A missing flag is off.
func FlagEnabled(snapshot rules.FlagSnapshot, uid, key string) bool {
	return uid != "" && rolloutHash.Available() && enabled(snapshot, uid, key)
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
