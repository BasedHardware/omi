package conversationviews

import (
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// Python's count reads no deleted_conversations marker and never tests sync_merged_into
// (conversation_visibility_counts.count_hidden): a row with either, without deleted: true,
// still counts. Record merges set deleted: true on donors (record_wal_merge.py), which hides them.
func TestCountKeepsRowsPythonKeeps(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	filter := conversations.Filter{IncludeDiscarded: true}
	seedDetail(t, b, "visible", nil)
	seedDetail(t, b, "marked", nil)
	seedDetail(t, b, "merged", map[string]any{"sync_merged_into": "visible"})
	seedDetail(t, b, "donor", map[string]any{"sync_merged_into": "visible", "deleted": true})
	seedDetail(t, b, "recording", map[string]any{"recording": true})
	marker := b.Raw.Doc("users/" + ownerID + "/deleted_conversations/marked")
	if _, err := marker.Set(t.Context(), map[string]any{"reason": "fixture"}); err != nil {
		t.Fatal(err)
	}
	if count, err := store.Count(t.Context(), call, filter); err != nil || count != 3 {
		t.Fatalf("count = %d, %v; Python answers 3 (visible, marked, merged)", count, err)
	}
	b.Mark(t, ownerID, map[string]any{"wipe_status": "pending"})
	if count, err := store.Count(t.Context(), call, filter); !errors.Is(err, docstore.ErrOwnerDeleting) || count != 0 {
		t.Fatalf("count during account deletion = %d, %v; want 0 and ErrOwnerDeleting", count, err)
	}
}

func TestQuarantineCollection(t *testing.T) {
	for _, tc := range []struct {
		name   string
		fields map[string]any
	}{
		{"flag only", map[string]any{"pre_pairing_quarantined": true}},
		{"reason only", map[string]any{"home_hidden_reason": "pre_account_untrusted_capture"}},
		{"both markers", map[string]any{"pre_pairing_quarantined": true, "home_hidden_reason": "pre_account_untrusted_capture"}},
		{"both and Home hidden", map[string]any{"home_hidden": true, "pre_pairing_quarantined": true, "home_hidden_reason": "pre_account_untrusted_capture"}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := newListFixture(t, clock.Fixed{T: listNow}, nil)
			call := apitest.CallForTest(t, ownerID)
			f.capture("visible", listNow.Add(-time.Hour), nil)
			f.capture("private", listNow.Add(-time.Minute), map[string]any{"folder_id": "work"})
			filter := conversations.Filter{IncludeDiscarded: true}
			if n, err := f.store.Count(t.Context(), call, filter); err != nil || n != 2 {
				t.Fatalf("before quarantine: count = %d, %v, want 2", n, err)
			}
			tc.fields["folder_id"] = "work"
			f.capture("private", listNow.Add(-time.Minute), tc.fields)
			page, err := f.store.readPage(t.Context(), call, conversationScan(10, 0), pageOptions{now: listNow})
			if err != nil || len(page.Rows) != 1 || page.Rows[0].ID != "visible" {
				t.Errorf("general list: %d rows, %v, want only visible", len(page.Rows), err)
			}
			if _, err := f.store.ReadDetail(t.Context(), call, "private", true); !errors.Is(err, ErrMissing) {
				t.Errorf("owner detail: %v", err)
			}
			if rows, err := f.store.InFolder(t.Context(), call, "work", folders.Page{Limit: 10, IncludeDiscarded: true}); err != nil || len(rows) != 0 {
				t.Errorf("folder: %d rows, %v", len(rows), err)
			}
			for _, filter := range []conversations.Filter{{HideHome: true}, {IncludeDiscarded: true}, {Statuses: []string{"in_progress"}}} {
				if n, err := f.store.Count(t.Context(), call, filter); err != nil || n != 1 {
					t.Errorf("after quarantine (%+v): count = %d, %v, want 1", filter, n, err)
				}
			}
		})
	}
}
