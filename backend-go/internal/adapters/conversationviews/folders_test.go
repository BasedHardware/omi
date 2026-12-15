package conversationviews

import (
	"encoding/json"
	"errors"
	"path"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// Expected IDs from backend/database/folders.py FirestoreFolders.conversations_in_folder
// on the emulator. Firestore filters discarded rows before paging, then Python
// removes deleted rows without refilling the window. seedDetail ties created_at,
// so the document IDs break ties in descending order.
func TestFolderPageKeepsDeletedRowsInOffsetAndLimit(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(""))
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: ownerID}})
	for _, id := range []string{"a", "b", "c", "d", "e"} {
		seedDetail(t, b, id, map[string]any{
			"folder_id": "work", "discarded": id == "e", "deleted": id == "c",
		})
	}

	for _, tc := range []struct {
		page folders.Page
		want []string
	}{
		{folders.Page{Limit: 2}, []string{"d"}},
		{folders.Page{Offset: 1, Limit: 1}, nil},
		{folders.Page{Offset: 2, Limit: 2}, []string{"b", "a"}},
		{folders.Page{Limit: 2, IncludeDiscarded: true}, []string{"e", "d"}},
		{folders.Page{Offset: 2, Limit: 2, IncludeDiscarded: true}, []string{"b"}},
		{folders.Page{Offset: 3, Limit: 2, IncludeDiscarded: true}, []string{"b", "a"}},
	} {
		views, err := store.InFolder(t.Context(), call, "work", tc.page)
		if err != nil {
			t.Fatalf("page %+v: %v", tc.page, err)
		}
		if len(views) != len(tc.want) {
			t.Errorf("page %+v: got %d rows, want IDs %q", tc.page, len(views), tc.want)
			continue
		}
		for i, view := range views {
			body, ok := view.Body.(map[string]any)
			if !ok {
				t.Fatalf("unexpected folder body %T", view.Body)
			}
			if id := wireObject(t, body)["id"]; id != tc.want[i] {
				t.Errorf("page %+v row %d: got ID %v, want %q", tc.page, i, id, tc.want[i])
			}
		}
	}
}

func TestFolderViewsPageAndMoveProjection(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	started := time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)
	for _, id := range []string{"a", "b", "c"} {
		seedDetail(t, b, id, map[string]any{
			"folder_id": "work", "discarded": false, "language": "en",
			"started_at": started, "finished_at": started,
			"structured": map[string]any{"title": "Folder note", "category": "work", "emoji": "🧠"},
		})
	}
	row, err := store.One(t.Context(), call, "c")
	body, ok := row.Body.(map[string]any)
	if err != nil || !ok {
		t.Fatalf("move view = %+v, %v", row, err)
	}
	assertFolderWire(t, body, "c", true)
	page, err := store.InFolder(t.Context(), call, "work", folders.Page{Limit: 1, Offset: 1})
	if err != nil || len(page) != 1 {
		t.Fatalf("folder page = %+v, %v", page, err)
	}
	body, ok = page[0].Body.(map[string]any)
	if !ok {
		t.Fatalf("folder row = %+v", page[0])
	}
	assertFolderWire(t, body, "b", false)
}

func assertFolderWire(t *testing.T, body map[string]any, id string, hydrated bool) {
	t.Helper()
	wire := wireObject(t, body)
	note, ok := wire["structured"].(map[string]any)
	if !ok || note["category"] != "work" || note["emoji"] != "🧠" || wire["language"] != "en" || wire["id"] != id {
		t.Fatalf("folder metadata = %#v", wire)
	}
	for _, key := range []string{"updated_at", "arrival_at", "recorded_start", "recorded_end", "clock"} {
		if (wire[key] != nil) != hydrated {
			t.Errorf("%s = %v, hydrated=%t", key, wire[key], hydrated)
		}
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

	err = b.Store.ReadTenant(t.Context(), call, func(tx docstore.TenantReadTx) error {
		rows, scanErr := tx.ScanChildren(nil, pageScan(conversationScan(10, 0)))
		if scanErr != nil {
			return scanErr
		}
		seedDetail(t, b, "visible", map[string]any{"user_title": "New title"})
		for _, row := range rows {
			var detail Detail
			opts := pageOptions{archive: true}
			listErr := visibleCandidate(tx, row, opts, true)
			if listErr == nil {
				detail, listErr = store.listCandidate(tx, ownerID, row, opts)
			}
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
				// Python's list read shows an enhanced transcript it cannot open as empty.
				if listErr != nil || detail.Protection != "enhanced" || len(detail.Segments) != 0 {
					t.Errorf("protected list projection = %+v, %v", detail, listErr)
				}
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	// Python's list query reads no tombstones; a deleted conversation's document is gone.
	if page, listErr := store.List(t.Context(), call, conversations.Filter{Limit: 10, IncludeDiscarded: true}); listErr != nil || len(page.Rows) != 3 {
		t.Fatalf("list page %+v %v", page, listErr)
	}
	page, err := store.List(t.Context(), call, conversations.Filter{Limit: 1, IncludeDiscarded: true})
	if err != nil || len(page.Rows) != 1 || page.Rows[0].Title != "New title" || !page.Rows[0].UpdatedAt.After(old.UpdateTime) {
		t.Fatalf("next list projection = %+v, %v", page, err)
	}
}

func TestStructuredFolderRows(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	sections := []any{map[string]any{"heading": "Plan", "body_markdown": "Next steps"}}
	events := []any{map[string]any{"title": "Review", "start": "2026-01-02T12:00:00Z"}}
	actions := []any{map[string]any{"description": "Send notes", "completed": false}}
	for _, id := range []string{"locked", "open"} {
		seedDetail(t, b, id, map[string]any{"folder_id": "work", "discarded": false, "is_locked": id == "locked",
			"structured": map[string]any{"sections": sections, "events": events, "action_items": actions}})
	}
	page, err := store.InFolder(t.Context(), call, "work", folders.Page{Limit: 2})
	if err != nil || len(page) != 2 {
		t.Fatalf("folder = %+v, %v", page, err)
	}
	for _, view := range page {
		body, ok := view.Body.(map[string]any)
		if !ok {
			t.Fatalf("body = %#v", view.Body)
		}
		wire := wireObject(t, body)
		note, ok := wire["structured"].(map[string]any)
		wantEvents, wantActions := events, actions
		if wire["id"] == "locked" {
			wantEvents, wantActions = []any{}, []any{}
		}
		if !ok {
			t.Fatal("missing structured note")
		}
		for key, want := range map[string][]any{"sections": sections, "events": wantEvents, "action_items": wantActions} {
			got, err := json.Marshal(note[key])
			expected, marshalErr := json.Marshal(want)
			if err != nil || marshalErr != nil || string(got) != string(expected) {
				t.Errorf("%v %s = %s, want %s (%v, %v)", wire["id"], key, got, expected, err, marshalErr)
			}
		}
	}
}
