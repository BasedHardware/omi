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

func TestCountExcludesConversationWithSeparateTombstone(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	filter := conversations.Filter{IncludeDiscarded: true}
	seedDetail(t, b, "visible", nil)
	seedDetail(t, b, "to-delete", nil)
	seedDetail(t, b, "recording", map[string]any{"recording": true})

	if count, err := store.Count(t.Context(), call, filter); err != nil || count != 2 {
		t.Fatalf("count before deletion = %d, %v; want 2", count, err)
	}
	marker := b.Raw.Doc("users/" + ownerID + "/deleted_conversations/to-delete")
	if _, err := marker.Set(t.Context(), map[string]any{"reason": "fixture"}); err != nil {
		t.Fatal(err)
	}
	if count, err := store.Count(t.Context(), call, filter); err != nil || count != 1 {
		t.Fatalf("count after deletion = %d, %v; want 1", count, err)
	}
	b.Mark(t, ownerID, map[string]any{"wipe_status": "pending"})
	if count, err := store.Count(t.Context(), call, filter); !errors.Is(err, docstore.ErrOwnerDeleting) || count != 0 {
		t.Fatalf("count during account deletion = %d, %v; want 0 and ErrOwnerDeleting", count, err)
	}
}
