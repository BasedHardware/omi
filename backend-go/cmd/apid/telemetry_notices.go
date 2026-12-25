package main

import (
	"context"
	"crypto"
	"encoding/hex"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/edgestore"
	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// maintenanceNoticeKey is utils/maintenance_notice.py MAINTENANCE_NOTICE_FLAG_KEY.
const maintenanceNoticeKey = "maintenance_notice"

// telemetryNotices is the telemetry unit's maintenance-notice rule, read from the flag store as
// utils/maintenance_notice.py notice_for_uid and notice_ids read it: omi_flags.evaluate with no
// platform for the caller, and the rule's payload whoever the caller is.
type telemetryNotices struct {
	snapshot func(context.Context, apix.Call) rules.FlagSnapshot
}

// noticesFrom reads the rule from the process's flag store. Without one there is no rule, as in
// Python when the store is unconfigured.
func noticesFrom(flags *edgestore.Flags) telemetryNotices {
	if flags == nil {
		return telemetryNotices{}
	}
	return telemetryNotices{flags.Snapshot}
}

func (n telemetryNotices) Rule(ctx context.Context, call apix.Call) (telemetry.NoticeRule, error) {
	if n.snapshot == nil {
		return telemetry.NoticeRule{}, nil
	}
	for _, r := range n.snapshot(ctx, call).Rules {
		if r.Key != maintenanceNoticeKey {
			continue
		}
		uid := call.Tenant()
		// Bucketing, not security: PostHog's SHA-1 formula (utils/omi_flags.py rollout_hash).
		h := crypto.SHA1.New()
		_, _ = h.Write([]byte(r.Key + "." + uid))
		bucket := rules.RolloutBucket(hex.EncodeToString(h.Sum(nil))[:15])
		resolved := rules.Evaluate(r, uid, "", bucket)
		return telemetry.NoticeRule{Admits: resolved.Enabled, Payload: resolved.Payload, RulePayload: r.Payload}, nil
	}
	return telemetry.NoticeRule{}, nil
}
