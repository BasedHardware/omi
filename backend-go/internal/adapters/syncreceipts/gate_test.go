package syncreceipts

import (
	"context"
	"encoding/json"
	"os"
	"strconv"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func snapshot(rs ...rules.FlagRule) func(context.Context, apix.Call) rules.FlagSnapshot {
	return func(context.Context, apix.Call) rules.FlagSnapshot {
		return rules.FlagSnapshot{Configured: true, Loaded: true, Rules: rs}
	}
}

// The bucket is Python's omi_flags.rollout_hash, pinned by the edge unit's vectors.
func TestRolloutBucketMatchesPython(t *testing.T) {
	raw, err := os.ReadFile("../../api/edge/rules/testdata/rollout_hash.json")
	if err != nil {
		t.Fatal(err)
	}
	var vectors []struct {
		Key    string `json:"key"`
		UID    string `json:"uid"`
		Bucket string `json:"bucket"`
	}
	if err := json.Unmarshal(raw, &vectors); err != nil || len(vectors) == 0 {
		t.Fatal(err, len(vectors))
	}
	for _, v := range vectors {
		want, err := strconv.ParseFloat(v.Bucket, 64)
		if err != nil || rolloutBucket(v.Key, v.UID) != want {
			t.Errorf("rolloutBucket(%q, %q) = %v, Python %s", v.Key, v.UID, rolloutBucket(v.Key, v.UID), v.Bucket)
		}
	}
}

// Python's reliability_experiments.enabled: omi_flags.evaluate(rule, uid) with no platform.
func TestGateEvaluatesTheAccountsRule(t *testing.T) {
	const uid = "owner"
	c := apitest.CallForTest(t, uid)
	bucket := rolloutBucket(api.ReceiptLongPoll, uid)
	rule := func(mutate func(*rules.FlagRule)) rules.FlagRule {
		r := rules.FlagRule{Key: api.ReceiptLongPoll, Active: true, Rollout: 100}
		mutate(&r)
		return r
	}
	for _, tc := range []struct {
		name string
		gate Gate
		want bool
	}{
		{"no snapshot", Gate{}, false},
		{"no rule", Gate{Snapshot: snapshot()}, false},
		{"another key", Gate{Snapshot: snapshot(rule(func(r *rules.FlagRule) { r.Key = "another_key" }))}, false},
		{"everyone", Gate{Snapshot: snapshot(rule(func(*rules.FlagRule) {}))}, true},
		{"inactive", Gate{Snapshot: snapshot(rule(func(r *rules.FlagRule) { r.Active = false }))}, false},
		{"denied", Gate{Snapshot: snapshot(rule(func(r *rules.FlagRule) { r.DenyUIDs = []string{uid} }))}, false},
		{"allowed at zero", Gate{Snapshot: snapshot(rule(func(r *rules.FlagRule) { r.Rollout, r.AllowUIDs = 0, []string{uid} }))}, true},
		{"inside rollout", Gate{Snapshot: snapshot(rule(func(r *rules.FlagRule) { r.Rollout = bucket*100 + 0.01 }))}, true},
		{"outside rollout", Gate{Snapshot: snapshot(rule(func(r *rules.FlagRule) { r.Rollout = bucket * 100 }))}, false},
		// A server read carries no platform, so a platform-limited rule admits nobody.
		{"platform limited", Gate{Snapshot: snapshot(rule(func(r *rules.FlagRule) { r.Platforms = []string{"ios"} }))}, false},
	} {
		if tc.gate.Snapshot != nil && LongPollEnabled(tc.gate.Snapshot(t.Context(), c), uid) != tc.want {
			t.Errorf("%s: worker and apid disagree on receipt_long_poll", tc.name)
		}
		if got := tc.gate.Enabled(t.Context(), c, api.ReceiptLongPoll); got != tc.want {
			t.Errorf("%s: %v", tc.name, got)
		}
	}
}

// A payload is served only from a snapshot the store confirmed recently.
// Python: test_default_on_names_are_on_without_a_rule_and_off_only_by_an_explicit_false.
func TestDefaultOnKeysAreOffOnlyByARule(t *testing.T) {
	c := apitest.CallForTest(t, "owner")
	for _, key := range []string{"end_button_by_device", "instant_live_text"} {
		for _, tc := range []struct {
			name string
			gate Gate
			want bool
		}{
			{"no snapshot", Gate{}, true},
			{"no rule", Gate{Snapshot: snapshot()}, true},
			{"unreadable store", Gate{Snapshot: func(context.Context, apix.Call) rules.FlagSnapshot {
				return rules.FlagSnapshot{Configured: true}
			}}, true},
			{"rule at 100 %", Gate{Snapshot: snapshot(rules.FlagRule{Key: key, Active: true, Rollout: 100})}, true},
			{"rule at 0 %", Gate{Snapshot: snapshot(rules.FlagRule{Key: key, Active: true})}, false},
			{"inactive rule", Gate{Snapshot: snapshot(rules.FlagRule{Key: key, Rollout: 100})}, false},
		} {
			if got := tc.gate.Enabled(t.Context(), c, key); got != tc.want {
				t.Errorf("%s, %s: %v, want %v", key, tc.name, got, tc.want)
			}
		}
	}
}

func TestFreshPayload(t *testing.T) {
	rule := rules.FlagRule{Key: "k", Active: true, Rollout: 100, Payload: `{"days":30}`}
	for _, c := range []struct {
		name string
		rule rules.FlagRule
		age  time.Duration
		want bool
	}{
		{"fresh", rule, time.Minute, true},
		{"stale", rule, time.Hour, false},
		{"inactive", rules.FlagRule{Key: "k", Rollout: 100, Payload: "{}"}, 0, false},
		{"another key", rules.FlagRule{Key: "other", Active: true, Rollout: 100}, 0, false},
	} {
		gate := Gate{Snapshot: func(context.Context, apix.Call) rules.FlagSnapshot {
			return rules.FlagSnapshot{Configured: true, Loaded: true, Age: c.age, Rules: []rules.FlagRule{c.rule}}
		}}
		payload, on := gate.FreshPayload(t.Context(), apitest.CallForTest(t, "owner"), "k", 3*time.Minute)
		if on != c.want || on && payload != rule.Payload {
			t.Errorf("%s: %q %v", c.name, payload, on)
		}
	}
}
