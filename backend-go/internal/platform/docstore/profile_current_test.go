package docstore_test

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestCurrentProfileFollowsDeletions(t *testing.T) {
	t.Parallel()
	written := time.Date(2026, 1, 2, 3, 0, 0, 0, time.UTC)
	later := written.Add(time.Hour)
	generated := map[string]any{"profile_text": "text", "source": "backend", "refreshed_at": "2026-01-02T03:00:00.000001+00:00"}
	marker := func(at any, fields map[string]any) map[string]any {
		row := map[string]any{"deleted_at": at}
		for key, value := range fields {
			row[key] = value
		}
		return row
	}
	for name, tc := range map[string]struct {
		profile map[string]any
		marker  map[string]any
		usable  bool
	}{
		"no deletion":             {generated, nil, true},
		"deleted later":           {generated, marker(later, nil), false},
		"deleted before":          {generated, marker(written.Add(-time.Minute), nil), true},
		"another server's clock":  {generated, marker(written.Add(-time.Second), nil), false},
		"odd recording date":      {generated, marker(later, map[string]any{"created_at": "31/02/1970", "started_at": -1}), false},
		"held":                    {generated, marker(later, map[string]any{"legal_hold_deferred": true}), false},
		"merged":                  {generated, marker(later, map[string]any{"sync_merged_into": "other"}), true},
		"empty recording":         {generated, marker(later, map[string]any{"empty_recording": true}), true},
		"the person's own edit":   {map[string]any{"profile_text": "text", "source": "user_edit"}, marker(later, nil), true},
		"unknown age":             {map[string]any{"profile_text": "text"}, marker(written, nil), false},
		"unknown age, no deletes": {map[string]any{"profile_text": "text"}, nil, true},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			b := open(t)
			if tc.marker != nil {
				if _, err := b.Raw.Doc("users/reader/deleted_conversations/c").Set(t.Context(), tc.marker); err != nil {
					t.Fatal(err)
				}
			}
			err := b.Store.ReadTenant(t.Context(), &alive{tenant: "reader"}, func(tx docstore.TenantReadTx) error {
				got, err := tx.CurrentProfile(tc.profile)
				if (got != nil) != tc.usable {
					t.Errorf("usable: %v, want %v", got != nil, tc.usable)
				}
				return err
			})
			if err != nil {
				t.Fatal(err)
			}
		})
	}
}
