package main

import (
	"testing"
	"time"
)

func TestDirectFreshPolicy(t *testing.T) {
	for _, key := range []string{"CONVERSATIONS_V3", "CONVERSATIONS_V3_STAGE", "OMI_DEPLOYMENT", "FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED", "FIRST_WEEK_SUMMARY_DEADLINE_HOURS", "SERVER_BATCH_ONLY_ENABLED", "SERVER_BATCH_ONLY_MOBILE_PERCENT"} {
		t.Setenv(key, "")
	}
	t.Setenv("OMI_ENV_STAGE", "prod")
	t.Setenv("BATCH_PIPELINE_ENABLED", "true")
	t.Setenv("BATCH_PIPELINE_PERCENT", "42.5")
	t.Setenv("BATCH_PIPELINE_UID_ALLOWLIST", "one, two")
	if freshSettings("based-hardware") != nil {
		t.Fatal("unconfigured mobile cohort")
	}
	t.Setenv("SERVER_BATCH_ONLY_MOBILE_PERCENT", "100")
	f := freshSettings("based-hardware")
	if f == nil || f.BatchPercent != 42.5 || !f.BatchOwners["two"] || f.V3Stage != "beta" || f.FirstWeek != 168*time.Hour {
		t.Fatal("invalid fresh settings")
	}
	for key, value := range map[string]string{"OMI_ENV_STAGE": "dev", "OMI_DEPLOYMENT": "dev", "BATCH_PIPELINE_ENABLED": "false", "SERVER_BATCH_ONLY_ENABLED": "false", "SERVER_BATCH_ONLY_MOBILE_PERCENT": "NaN", "BATCH_PIPELINE_PERCENT": "-1", "FIRST_WEEK_SUMMARY_DEADLINE_HOURS": "Inf"} {
		t.Run(key, func(t *testing.T) {
			t.Setenv(key, value)
			if freshSettings("based-hardware") != nil {
				t.Fatal("unsafe admission")
			}
		})
	}
}
