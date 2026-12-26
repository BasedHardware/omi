package adminopstailstore

import (
	"context"
	"crypto"
	"encoding/hex"
	"errors"
	"slices"
	"time"

	"google.golang.org/api/firestore/v1"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ChunkControls checks mobile eligibility and the serving database's TTL field.
type ChunkControls struct {
	Snapshot func(context.Context, apix.Call) rules.FlagSnapshot
	Fields   *firestore.ProjectsDatabasesCollectionGroupsFieldsService
	Database string
}

// Enrolled preserves the server-side platform filter and PostHog cohort.
func (d ChunkControls) Enrolled(ctx context.Context, c apix.Call, platform string) (bool, error) {
	const key = "mobile-private-chunk-diagnostics"
	for _, rule := range d.Snapshot(ctx, c).Rules {
		if rule.Key == key && slices.Contains(rule.Surfaces, "mobile") && crypto.SHA1.Available() {
			h := crypto.SHA1.New()
			_, _ = h.Write([]byte(key + "." + c.Tenant()))
			bucket := rules.RolloutBucket(hex.EncodeToString(h.Sum(nil))[:15])
			return rules.Evaluate(rule, c.Tenant(), platform, bucket).Enabled, nil
		}
	}
	return false, nil
}

// RetentionReady confirms ACTIVE on each upload, including retries.
func (d ChunkControls) RetentionReady(ctx context.Context, c apix.Call) error {
	if err := c.Err(); err != nil {
		return err
	}
	bounded, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	field, err := d.Fields.Get(d.Database + "/collectionGroups/mobile_chunk_diagnostics/fields/expires_at").Context(bounded).Do()
	if err != nil || field.TtlConfig == nil || field.TtlConfig.State != "ACTIVE" {
		return errors.New("inactive chunk retention")
	}
	return nil
}
