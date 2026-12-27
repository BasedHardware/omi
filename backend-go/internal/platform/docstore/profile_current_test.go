package docstore_test

import (
	"fmt"
	"maps"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestCurrentProfileFollowsDeletions(t *testing.T) {
	t.Parallel()
	written := time.Date(2026, 1, 2, 3, 0, 0, 0, time.UTC)
	later := written.Add(time.Hour)
	generated := map[string]any{"profile_text": "text", "source": "backend", "refreshed_at": "2026-01-02T03:00:00.000001+00:00"}
	fromApp := map[string]any{"profile_text": "text", "source": "client", "refreshed_at": generated["refreshed_at"]}
	readAt := func(at time.Time) map[string]any {
		return map[string]any{"profile_text": "text", "source": "backend", "refreshed_at": at.UTC().Format(time.RFC3339Nano), "sources_read_at": at.UTC().Format(time.RFC3339Nano)}
	}
	marker := func(at any, fields map[string]any) map[string]any {
		row := map[string]any{"deleted_at": at}
		maps.Copy(row, fields)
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
		"joined by a merge":       {generated, marker(later, map[string]any{"kept_by_merge": true}), true},
		"empty recording":         {generated, marker(later, map[string]any{"empty_recording": true}), true},
		"the person's own edit":   {map[string]any{"profile_text": "text", "source": "user_edit"}, marker(later, nil), true},
		"unknown age":             {map[string]any{"profile_text": "text"}, marker(written, nil), false},
		"unknown age, no deletes": {map[string]any{"profile_text": "text"}, nil, true},
		"no offset":               {map[string]any{"profile_text": "text", "source": "backend", "refreshed_at": "2026-01-02T03:00:00"}, marker(later, nil), false},
		"no offset, before":       {map[string]any{"profile_text": "text", "source": "backend", "refreshed_at": "2026-01-02T03:00:00"}, marker(written.Add(-time.Minute), nil), true},
		"from an app, no deletes": {fromApp, nil, true},
		"from an app":             {fromApp, marker(written.Add(-24*time.Hour), nil), false},
		"an automatic merge":      {fromApp, map[string]any{"absorbed_by_refinement": true}, true},
		"stored after the read":   {readAt(time.Now().Add(-time.Minute)), marker(time.Now().Add(-5*time.Minute), nil), false},
		"stored before the read":  {readAt(time.Now().Add(time.Minute)), marker(time.Now(), nil), true},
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

func TestCurrentProfileAmongManyAutomaticRecords(t *testing.T) {
	t.Parallel()
	b := open(t)
	profile := map[string]any{"profile_text": "text", "source": "backend", "refreshed_at": "2026-01-02T03:00:00+00:00"}
	mark := func(id string, row map[string]any) {
		row["deleted_at"] = time.Now()
		if _, err := b.Raw.Doc("users/reader/deleted_conversations/"+id).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	usable := func() bool {
		var got map[string]any
		err := b.Store.ReadTenant(t.Context(), &alive{tenant: "reader"}, func(tx docstore.TenantReadTx) error {
			var err error
			got, err = tx.CurrentProfile(profile)
			return err
		})
		if err != nil {
			t.Fatal(err)
		}
		return got != nil
	}
	for i := range 199 {
		mark(fmt.Sprintf("a%03d", i), map[string]any{"empty_recording": true})
	}
	if !usable() {
		t.Error("recordings without words ended the profile")
	}
	mark("b", map[string]any{"empty_recording": true})
	if usable() {
		t.Error("records past the limit were not counted as a deletion")
	}
}
