package userstailstore

import (
	"context"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// SeedSummary replaces a fixture day without touching the referenced memories.
func (s Store) SeedSummary(ctx context.Context, c apix.Call, id string, data doc) error {
	if s.Stage != "local" && s.Stage != "offline" || !strings.HasPrefix(id, "dev-harness-daily-summary-") {
		return docstore.ErrOwnerMismatch
	}
	ref, err := docstore.Doc("users", c.Tenant(), "daily_summaries", id)
	if err != nil {
		return err
	}
	return s.Docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error { return tx.Set(ref, data) })
}
