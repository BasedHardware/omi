package main

import (
	"math"
	"os"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/listenbatch"
)

// These are Python's existing fresh-capture controls. A missing batch
// configuration must not disable reconnects to recordings already owned.
func freshSettings(project string) *listenbatch.FreshPolicy {
	stage := os.Getenv("OMI_ENV_STAGE")
	if !slices.Contains([]string{"dev", "prod", "local", "offline"}, stage) ||
		(project == "based-hardware" && stage != "prod") ||
		(os.Getenv("OMI_DEPLOYMENT") != "" && os.Getenv("OMI_DEPLOYMENT") != stage) ||
		os.Getenv("BATCH_PIPELINE_ENABLED") != "true" ||
		!slices.Contains([]string{"", "true", "on", "1"}, os.Getenv("SERVER_BATCH_ONLY_ENABLED")) {
		return nil
	}
	mobile, ok := configuredPercent(os.Getenv("SERVER_BATCH_ONLY_MOBILE_PERCENT"))
	if !ok || mobile == 0 {
		return nil
	}
	batch, ok := configuredPercent(os.Getenv("BATCH_PIPELINE_PERCENT"))
	if !ok {
		return nil
	}
	policy := &listenbatch.FreshPolicy{
		Stage: stage, MobilePercent: mobile, BatchPercent: batch,
		BatchOwners: ownerSet(os.Getenv("BATCH_PIPELINE_UID_ALLOWLIST")),
		V3Owners:    ownerSet(os.Getenv("CONVERSATIONS_V3_UID_ALLOWLIST")),
		V3Stage:     os.Getenv("CONVERSATIONS_V3_STAGE"),
		Holdout:     !slices.Contains([]string{"0", "off", "false", "no"}, strings.ToLower(strings.TrimSpace(os.Getenv("CONVERSATIONS_V3_HOLDOUT")))),
	}
	if os.Getenv("CONVERSATIONS_V3") == "off" {
		policy.V3Stage = "off"
	} else if policy.V3Stage == "" {
		policy.V3Stage = "beta"
	}
	if !slices.Contains([]string{"off", "beta", "all"}, policy.V3Stage) {
		return nil
	}
	return configureFirstWeek(policy)
}

func configureFirstWeek(policy *listenbatch.FreshPolicy) *listenbatch.FreshPolicy {
	if v := os.Getenv("FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED"); v == "" || v == "true" {
		policy.FirstWeek = 168 * time.Hour
		if raw := os.Getenv("FIRST_WEEK_SUMMARY_DEADLINE_HOURS"); raw != "" {
			hours, err := strconv.ParseFloat(raw, 64)
			if err != nil || math.IsNaN(hours) || hours < 0 || hours > float64(math.MaxInt64)/float64(time.Hour) {
				return nil
			}
			policy.FirstWeek = time.Duration(hours*3600) * time.Second
		}
	} else if v != "false" {
		return nil
	}
	return policy
}

func configuredPercent(value string) (float64, bool) {
	if value == "" {
		return 0, true
	}
	pct, err := strconv.ParseFloat(value, 64)
	return pct, err == nil && pct >= 0 && pct <= 100
}

func ownerSet(value string) map[string]bool {
	owners := map[string]bool{}
	for raw := range strings.SplitSeq(value, ",") {
		if uid := strings.TrimSpace(raw); uid != "" {
			owners[uid] = true
		}
	}
	return owners
}
