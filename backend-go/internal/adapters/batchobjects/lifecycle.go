package batchobjects

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/url"
	"slices"
	"strconv"
	"time"

	"google.golang.org/api/googleapi"
	gcs "google.golang.org/api/storage/v1"
)

// ErrStagingLifecycle means abandoned audio does not have the required bounded retention.
var ErrStagingLifecycle = errors.New("invalid session staging lifecycle")

// StagingDays is how long the bucket rule keeps a session's staged audio at now: at least, and at most.
//
// #29267: tolerate only the incident rule, or its 21-day form. Restoring
// seven days early works without another rollout. This does not change
// compute eligibility. The end leaves time to save lasting audio copies
// first (SCA-10711).
func StagingDays(now time.Time) (least, most int) {
	if !now.Before(time.Date(2026, time.December, 22, 0, 0, 0, 0, time.UTC)) &&
		now.Before(time.Date(2027, time.January, 27, 0, 0, 0, 0, time.UTC)) {
		return 14, 21
	}
	return 7, 7
}

// CheckStagingLifecycle verifies the same cleanup contract at both entry points.
// The generated GCS condition type loses the distinction between absent
// filters and zero-valued ones such as daysSinceCustomTime: 0. Keep the
// original fields so even those restrictions disqualify a rule.
func CheckStagingLifecycle(ctx context.Context, client *http.Client, base, bucket, prefix string, now time.Time) error {
	endpoint := base + "b/" + url.PathEscape(bucket) + "?fields=lifecycle,softDeletePolicy,retentionPolicy,defaultEventBasedHold"
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, endpoint, nil)
	if err != nil {
		return err
	}
	resp, err := client.Do(req)
	if err != nil {
		return err
	}
	return errors.Join(validateStagingLifecycle(resp, bucket, prefix, now), resp.Body.Close())
}

func validateStagingLifecycle(resp *http.Response, name, prefix string, now time.Time) error {
	if err := googleapi.CheckResponse(resp); err != nil {
		return err
	}
	var bucket struct {
		SoftDeletePolicy struct {
			Duration json.Number `json:"retentionDurationSeconds"`
		} `json:"softDeletePolicy"`
		RetentionPolicy struct {
			Period json.Number `json:"retentionPeriod"`
			Locked bool        `json:"isLocked"`
		} `json:"retentionPolicy"`
		DefaultEventBasedHold bool `json:"defaultEventBasedHold"`
		Lifecycle             struct {
			Rules []struct {
				Action    gcs.BucketLifecycleRuleAction `json:"action"`
				Condition map[string]json.RawMessage    `json:"condition"`
			} `json:"rule"`
		} `json:"lifecycle"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&bucket); err != nil {
		return err
	}
	// GCS encodes durations as decimal strings. Only absent or zero is safe.
	for _, duration := range []json.Number{bucket.SoftDeletePolicy.Duration, bucket.RetentionPolicy.Period} {
		if duration != "" && duration != "0" {
			return ErrStagingLifecycle
		}
	}
	if bucket.RetentionPolicy.Locked || bucket.DefaultEventBasedHold {
		return ErrStagingLifecycle
	}
	least, most := StagingDays(now)
	for _, rule := range bucket.Lifecycle.Rules {
		var prefixes []string
		if rule.Action.Type != "Delete" || len(rule.Condition) != 2 ||
			json.Unmarshal(rule.Condition["matchesPrefix"], &prefixes) != nil || !slices.Contains(prefixes, prefix) {
			continue
		}
		age := string(rule.Condition["age"])
		if age == "7" {
			return nil
		}
		if (age == strconv.Itoa(least) || age == strconv.Itoa(most)) && len(prefixes) == 1 && name == "based-hardware-batch-pipeline-staging" &&
			prefix == "batch-pipeline/batch_pipeline_prod/session-staging/" {
			return nil
		}
	}
	return ErrStagingLifecycle
}
