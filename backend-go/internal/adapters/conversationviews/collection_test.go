package conversationviews

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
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
