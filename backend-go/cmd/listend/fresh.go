package main

import (
	"math"
	"os"
	"slices"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/listenbatch"
)

// Only effective, deployment-wide values belong here. The runtime ramp,
// owner membership, holdout and capability are still resolved per capture.
type freshSnapshot struct {
	Intake        string   `json:"intake"`
	MobilePercent float64  `json:"mobile_percent"`
	BatchFallback *float64 `json:"batch_fallback_percent"`
	Overrides     string   `json:"owner_overrides"`
	V3Stage       string   `json:"v3_stage"`
	Holdout       *bool    `json:"v3_holdout"`
}

func (f freshSnapshot) compatible() bool {
	return f.Intake == "mobile_batch" && f.Overrides == "firestore_only" &&
		f.MobilePercent > 0 && f.MobilePercent <= 100 &&
		f.BatchFallback != nil && *f.BatchFallback >= 0 && *f.BatchFallback <= 100 &&
		f.Holdout != nil && slices.Contains([]string{"off", "beta", "all"}, f.V3Stage)
}

func freshSettings(doc directPolicy) *listenbatch.FreshPolicy {
	f := doc.Fresh
	if !f.compatible() || !slices.Contains([]string{"", "true", "on", "1"}, os.Getenv("SERVER_BATCH_ONLY_ENABLED")) ||
		(os.Getenv("CONVERSATIONS_V3") == "off" && f.V3Stage != "off") {
		return nil
	}
	return configureFirstWeek(&listenbatch.FreshPolicy{
		Stage: doc.Stage, MobilePercent: f.MobilePercent, BatchPercent: *f.BatchFallback,
		V3Stage: f.V3Stage, Holdout: *f.Holdout, SealPercent: sealOwnerPercent(),
	})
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
