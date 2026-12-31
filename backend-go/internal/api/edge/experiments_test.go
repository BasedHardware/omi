package edge

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
)

func TestExperimentAudienceParity(t *testing.T) {
	now := time.Unix(1800000000, 500000000).UTC()
	var e experiment
	if !e.parse(`{"experiment":{"audience":{"plans":["trial"],"wore_within_days":1,"first_connection_within_days":7}}}`) {
		t.Fatal("valid recency rule rejected")
	}
	h := PendantHistory{First: now.AddDate(0, 0, -7), Last: now.AddDate(0, 0, -1), Proven: true}
	read := func(bool, bool) PendantHistory { return h }
	sub := map[string]any{"plan": "plus"}
	user := map[string]any{"subscription": sub}
	for _, end := range []any{now.Unix() + 1, 1800000000.75} {
		sub["trial_end"] = end
		if !e.Audience.admits(user, now, read) {
			t.Errorf("trial end %v rejected", end)
		}
	}
	h.Last = h.Last.Add(-time.Second)
	if e.Audience.admits(user, now, read) {
		t.Fatal("old wear admitted")
	}
	h.Last = now
	user["paired_pendants"] = map[string]any{"old": map[string]any{"first_paired_at": now.AddDate(0, 0, -8)}}
	if e.Audience.admits(user, now, read) {
		t.Fatal("new history reset old pairing")
	}
	if trialLive(1800000000.25, now) || trialLive(true, now) {
		t.Fatal("invalid or expired trial")
	}
	for _, bad := range []string{`{"experiment":{"audience":{"wore_within_days":0}}}`, `{"experiment":{"audience":{"first_connection_within_days":-1}}}`} {
		var rule experiment
		if rule.parse(bad) {
			t.Fatal("invalid recency accepted")
		}
	}
}

func TestExperimentMinimumBucket(t *testing.T) {
	var e experiment
	// SHA-256("k:5841") starts with a word whose residue is bucket 1.
	if !e.parse(`{"experiment":{"arms":{"a":1,"b":1,"c":1000000}}}`) || e.draw("k", "5841") != "b" {
		t.Fatal("rounded-away second arm")
	}
}

func TestCloudAdmissionScope(t *testing.T) {
	r := rules.FlagRule{Key: "cloud_admission_gate", Active: true, Rollout: 100, Platforms: []string{"ios"}}
	check := func(age time.Duration, enforce, percent bool) {
		t.Helper()
		a, b := CloudAdmission(rules.FlagSnapshot{Loaded: true, Age: age, Rules: []rules.FlagRule{r}}, "owner")
		if a != enforce || b != percent {
			t.Fatalf("scope = %v %v", a, b)
		}
	}
	check(0, false, true)
	r.Payload = `{"full_rollout_percentage":100}`
	check(5*time.Minute, true, false)
	check(5*time.Minute+1, false, false)
	r.Payload = ""
	r.AllowUIDs = []string{"owner"}
	check(0, true, false)
	if full, pct := CloudAdmission(rules.FlagSnapshot{Loaded: true, RefreshFailed: true, Rules: []rules.FlagRule{r}}, "owner"); full || pct {
		t.Fatal("failed refresh enforced gate")
	}
	r.DenyUIDs = r.AllowUIDs
	check(0, false, false)
}
