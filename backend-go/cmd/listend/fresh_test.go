package main

import (
	"strings"
	"testing"
	"time"
)

func TestDirectFreshPolicy(t *testing.T) {
	for _, key := range []string{"CONVERSATIONS_V3", "OMI_DEPLOYMENT", "FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED", "FIRST_WEEK_SUMMARY_DEADLINE_HOURS", "SERVER_BATCH_ONLY_ENABLED"} {
		t.Setenv(key, "")
	}
	t.Setenv("OMI_ENV_STAGE", "prod")
	read := func(raw string) (directPolicy, bool) {
		pin, ok := loadPolicy(policyFixture(t, raw), "based-hardware", "omi-uc1", policyNow())
		return pin.policy, ok
	}
	doc, ok := read(validPolicy)
	f := freshSettings(doc)
	if !ok || f == nil || f.BatchPercent != 42.5 || f.MobilePercent != 100 || !f.Holdout || f.V3Stage != "beta" || f.FirstWeek != 168*time.Hour {
		t.Fatal("invalid fresh settings")
	}
	for before, after := range map[string]string{
		`"version":2`: `"version":1`, `"fresh"`: `"legacy"`,
		"mobile_batch": "disabled", "firestore_only": "ambient", "beta": "invalid",
		`"v3_holdout":true`: `"v3_holdout":null`, "100": "101", "42.5": "-1",
		`"batch_fallback_percent":42.5`: `"batch_fallback_percent":null`,
	} {
		if _, valid := read(strings.Replace(validPolicy, before, after, 1)); valid {
			t.Errorf("accepted incompatible %s", before)
		}
	}
	for key, value := range map[string]string{"CONVERSATIONS_V3": "off", "SERVER_BATCH_ONLY_ENABLED": "false", "FIRST_WEEK_SUMMARY_DEADLINE_HOURS": "Inf"} {
		t.Run(key, func(t *testing.T) {
			t.Setenv(key, value)
			if freshSettings(doc) != nil {
				t.Fatal("unsafe admission")
			}
		})
	}
}
