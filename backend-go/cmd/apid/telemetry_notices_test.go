package main

import (
	"context"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

// The telemetry unit reads the maintenance_notice rule as utils/maintenance_notice.py does:
// no rule, an inactive rule, a deny-listed caller or a platform-limited rule is off; the rule's
// payload is returned whoever the caller is (the dismiss route accepts its id).
func TestTelemetryNoticesFollowTheFlagRule(t *testing.T) {
	const payload = `{"id":"m1","title":"T","body":"B","show_until":"2999-01-01T00:00:00Z"}`
	call := apitest.CallForTest(t, detailOwner)
	for _, c := range []struct {
		name string
		rule *rules.FlagRule
		want telemetry.NoticeRule
	}{
		{"no rule", nil, telemetry.NoticeRule{}},
		{"inactive", &rules.FlagRule{Key: "maintenance_notice", Rollout: 100, Payload: payload}, telemetry.NoticeRule{RulePayload: payload}},
		{"everyone", &rules.FlagRule{Key: "maintenance_notice", Active: true, Rollout: 100, Payload: payload}, telemetry.NoticeRule{Admits: true, Payload: payload, RulePayload: payload}},
		{"allow-listed", &rules.FlagRule{Key: "maintenance_notice", Active: true, AllowUIDs: []string{detailOwner}, Payload: payload}, telemetry.NoticeRule{Admits: true, Payload: payload, RulePayload: payload}},
		{"denied", &rules.FlagRule{Key: "maintenance_notice", Active: true, Rollout: 100, DenyUIDs: []string{detailOwner}, Payload: payload}, telemetry.NoticeRule{RulePayload: payload}},
		{"nobody", &rules.FlagRule{Key: "maintenance_notice", Active: true, Payload: payload}, telemetry.NoticeRule{RulePayload: payload}},
		{"phones only", &rules.FlagRule{Key: "maintenance_notice", Active: true, Rollout: 100, Platforms: []string{"ios"}, Payload: payload}, telemetry.NoticeRule{RulePayload: payload}},
		{"other key", &rules.FlagRule{Key: "other", Active: true, Rollout: 100, Payload: payload}, telemetry.NoticeRule{}},
	} {
		n := telemetryNotices{func(context.Context, apix.Call) rules.FlagSnapshot {
			s := rules.FlagSnapshot{Configured: true, Loaded: true}
			if c.rule != nil {
				s.Rules = []rules.FlagRule{*c.rule}
			}
			return s
		}}
		got, err := n.Rule(t.Context(), call)
		if err != nil || got != c.want {
			t.Errorf("%s: %+v %v, want %+v", c.name, got, err, c.want)
		}
	}
	if got, err := noticesFrom(nil).Rule(t.Context(), call); err != nil || got != (telemetry.NoticeRule{}) {
		t.Errorf("no flag store: %+v %v", got, err)
	}
}
