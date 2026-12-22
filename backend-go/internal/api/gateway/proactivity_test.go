package gateway

import (
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
)

func TestMissingProactivityIdentity(t *testing.T) {
	t.Parallel()
	f := build(ChatPlan{})
	out, err := f.post(t, RouteChat, input(map[string]string{headerFeature: "proactivity_v2_summary"}, "{}"))
	if err != nil || out.Status != 400 || out.Reason != ReasonInvalidRequest || !strings.Contains(text(t, out), "invalid proactivity identity") || len(f.provider.steps) != 0 {
		t.Fatalf("unexpected reply %+v %v", out, err)
	}
}

func TestProactivityEnvelope(t *testing.T) {
	t.Parallel()
	const id = "7d1f5c0a-93a1-4a52-8a41-0c2f6f1f3b10"
	const producer = "commitment_followup"
	const feature = "proactivity_v2_" + producer
	const identity = "invalid proactivity identity"
	const attribution = "invalid proactivity attribution"
	caller := rules.Caller{Name: "backend", UserUID: "uid", UsageFeature: feature}
	for _, tc := range []struct{ field, value, want string }{
		{"item", strings.Repeat("F", 32), "invalid proactivity item"}, {"item", "f", "invalid proactivity item"},
		{"producer", "unknown", identity}, {"call", strings.ToUpper(id), identity},
		{"call", "00000000-0000-0000-0000-000000000000", attribution},
		{"step", "bogus", attribution}, {"step", "gate", "invalid proactivity step"}, {"step", "phrase", ""},
	} {
		h := map[string]string{"x-omi-proactivity-item": strings.Repeat("f", 32), "x-omi-proactivity-call": id, "x-omi-proactivity-producer": producer, "x-omi-proactivity-step": "phrase", headerRequestID: id, headerFeature: feature}
		h["x-omi-proactivity-"+tc.field] = tc.value
		in := input(h, "{}")
		if got := proactivityError(in, caller, rules.PayerOmi, id, []string{producer}); got != tc.want {
			t.Errorf("%s=%s: %q", tc.field, tc.value, got)
		}
		f := build(ChatPlan{})
		out, err := f.post(t, RouteChat, in)
		want := identity
		if tc.field == "item" {
			want = tc.want
		}
		if err != nil || out.Status != 400 || out.Reason != ReasonInvalidRequest || !strings.Contains(text(t, out), want) || len(f.provider.steps) != 0 {
			t.Fatalf("%s: %+v %v", tc.field, out, err)
		}
	}
}

func TestProactivityAttribution(t *testing.T) {
	t.Parallel()
	const id = "7d1f5c0a-93a1-4a52-8a41-0c2f6f1f3b10"
	const feature = "proactivity_v2_test"
	const identity = "invalid proactivity identity"
	in := input(map[string]string{
		"x-omi-proactivity-item": strings.Repeat("0", 32), "x-omi-proactivity-call": id,
		"x-omi-proactivity-producer": "test", "x-omi-proactivity-step": "generate",
	}, "{}")
	for _, tc := range []struct {
		name, uid, feature string
		payer              rules.Payer
		want               string
	}{
		{"other", "user", feature, rules.PayerOmi, identity},
		{"backend", "", feature, rules.PayerOmi, identity},
		{"backend", "user", feature, rules.PayerBYOK, identity},
		{"backend", "user", "wrong", rules.PayerOmi, "invalid proactivity attribution"},
		{"backend", "user", feature, rules.PayerOmi, ""},
	} {
		caller := rules.Caller{Name: tc.name, UserUID: tc.uid, UsageFeature: tc.feature}
		if got := proactivityError(in, caller, tc.payer, id, []string{"test"}); got != tc.want {
			t.Errorf("%+v: %q", tc, got)
		}
	}
}
