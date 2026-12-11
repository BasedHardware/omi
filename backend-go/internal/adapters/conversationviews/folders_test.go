package conversationviews

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestFolderViewsPageAndMoveProjection(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	for _, id := range []string{"a", "b", "c"} {
		seedDetail(t, b, id, map[string]any{"folder_id": "work", "discarded": false})
	}
	row, err := store.One(t.Context(), call, "c")
	body, ok := row.Body.(map[string]any)
	if err != nil || !ok || body["id"] != "c" {
		t.Fatalf("move view = %+v, %v", row, err)
	}
	page, err := store.InFolder(t.Context(), call, "work", folders.Page{Limit: 1, Offset: 1})
	if err != nil || len(page) != 1 {
		t.Fatalf("folder page = %+v, %v", page, err)
	}
	body, ok = page[0].Body.(map[string]any)
	if !ok || body["id"] != "b" {
		t.Fatalf("folder row = %+v", page[0])
	}
}
