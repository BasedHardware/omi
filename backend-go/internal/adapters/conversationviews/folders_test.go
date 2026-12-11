package conversationviews

import (
	"errors"
	"path"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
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

func TestListProjectionKeepsSnapshotVersionAndVisibility(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	seedDetail(t, b, "visible", map[string]any{"user_title": "Old title"})
	seedDetail(t, b, "tombstoned", nil)
	seedDetail(t, b, "protected", map[string]any{
		"data_protection_level": "enhanced", "transcript_segments": "unreadable",
	})
	doc := b.Raw.Doc("users/" + ownerID + "/conversations/visible")
	old, err := doc.Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if _, setErr := b.Raw.Doc("users/"+ownerID+"/deleted_conversations/tombstoned").Set(t.Context(), map[string]any{"reason": "fixture"}); setErr != nil {
		t.Fatal(setErr)
	}

	parent, err := docstore.Doc("users", ownerID)
	if err != nil {
		t.Fatal(err)
	}
	err = b.Store.FencedRead(t.Context(), call, ownerID, func(tx *docstore.Tx) error {
		rows, scanErr := tx.ScanChildren(parent, pageScan(conversationScan(10, 0)))
		if scanErr != nil {
			return scanErr
		}
		seedDetail(t, b, "visible", map[string]any{"user_title": "New title"})
		for _, row := range rows {
			detail, listErr := store.listCandidate(tx, ownerID, row, true, false, true)
			switch path.Base(row.Path) {
			case "visible":
				if listErr != nil || detail.Title != "Old title" || !detail.UpdatedAt.Equal(old.UpdateTime) {
					t.Errorf("snapshot projection = %+v, %v", detail, listErr)
				}
			case "tombstoned":
				if !errors.Is(listErr, ErrMissing) || detail.ID != "" {
					t.Errorf("tombstoned list projection = %+v, %v", detail, listErr)
				}
			case "protected":
				if !errors.Is(listErr, crypt.ErrUnreadable) || detail.ID != "" {
					t.Errorf("protected list projection = %+v, %v", detail, listErr)
				}
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	page, err := store.List(t.Context(), call, conversations.Filter{Limit: 10, IncludeDiscarded: true})
	if err != nil || len(page.Rows) != 1 || page.Rows[0].Title != "New title" || !page.Rows[0].UpdatedAt.After(old.UpdateTime) {
		t.Fatalf("next list projection = %+v, %v", page, err)
	}
}
