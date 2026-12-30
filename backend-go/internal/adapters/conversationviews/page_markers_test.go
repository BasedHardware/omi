package conversationviews

import (
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestPageMarkers(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New("")).WithMedia(shareIndexStub(ownerID), nil).WithMCPSearchCursor(strings.Repeat("k", 32), time.Hour)
	c := apitest.CallForTest(t, ownerID)
	visitor := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}})
	q := mcpoauth.ReadQuery{Now: time.Now(), Query: "needle", Zone: "UTC", Limit: 10}
	for _, id := range []string{"note", "another"} {
		seedDetail(t, b, id, mcpDoc{
			"visibility": "shared", "folder_id": "work", "discarded": false, "status": "completed",
			"started_at": nil, "finished_at": nil,
			"transcript_segments": []any{mcpDoc{"id": "s", "text": "needle", "is_user": false, "speaker": "SPEAKER_01", "start": 0, "end": 1}},
		})
	}
	for _, want := range []int{2, 1} {
		if want == 1 {
			if _, err := b.Raw.Doc("users/"+ownerID+"/deleted_conversations/note").Set(t.Context(), mcpDoc{}); err != nil {
				t.Fatal(err)
			}
		}
		views, err := store.InFolder(t.Context(), c, "work", folders.Page{Limit: 10})
		if err != nil || len(views) != want {
			t.Fatalf("folder %v %v", views, err)
		}
		page, err := store.MCPLiteral(t.Context(), c, q)
		if err != nil || len(mcpValue[[]mcpDoc](page["matches"])) != want || page["unreadable"] != 0 {
			t.Fatalf("search %v %v", page, err)
		}
		shared, err := store.Shared(t.Context(), visitor, "note")
		if want == 2 && (err != nil || shared.ID != "note") || want == 1 && (!errors.Is(err, conversations.ErrPrivate) || shared.ID != "") {
			t.Fatalf("shared %q %v", shared.ID, err)
		}
	}
}

func TestPageMarkerFailure(t *testing.T) {
	t.Parallel()
	store := New(nil, crypt.New(""))
	_, cancel, b := store.viewContext(t.Context())
	defer cancel()
	rows := []docstore.ScanRow{{Path: "conversations/a", Fields: mcpDoc{"id": "b"}}, {Path: "conversations/b"}}
	m := pageMarkers{}
	fail := func(ids []string) (docstore.DeletedSet, error) {
		if len(ids) != 2 {
			t.Fatalf("distinct lookups = %d", len(ids))
		}
		return docstore.DeletedSet{"a": false}, docstore.ErrDeletionsUnread
	}
	if e, ok := errors.AsType[*apix.Error](m.check(rows, b, fail)); !ok || e.Status != 503 || e.Detail != "Conversation list temporarily unavailable" || b.Charged != 2 {
		t.Fatalf("marker failure: %d %v", b.Charged, e)
	}
	partial := func([]string) (docstore.DeletedSet, error) { return docstore.DeletedSet{"a": true}, nil }
	if e, ok := errors.AsType[*apix.Error](pageMarkers{}.check(rows[:1], b, partial)); !ok || e.Status != 503 {
		t.Fatalf("incomplete marker response: %v", e)
	}
	var scan speechScan
	scan.markers, scan.budget = m, b
	page := speechPage{}
	prepared := []speechCandidate{{row: readmodel.Row{"id": "a"}}, {row: readmodel.Row{"id": "b"}}}
	err := scan.collect(mcpoauth.ReadQuery{Limit: 10}, rows, prepared, &page)
	if err != nil || page.examined != 2 || page.unreadable != 2 || len(page.matches) != 0 || page.last.ID != "b" {
		t.Fatalf("search: %+v %v", page, err)
	}
	b.MaxDocuments = 2
	if err := m.load([]string{"c"}, b, fail); !errors.Is(err, readmodel.ErrBudgetExhausted) {
		t.Fatalf("budget: %v", err)
	}
}

func TestSingleMarkerFailure(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(""))
	seedDetail(t, b, "note", mcpDoc{"status": "completed"})
	_, cancel, budget := store.viewContext(t.Context())
	defer cancel()
	budget.MaxDocuments = 0
	err := b.Store.ReadTenant(t.Context(), apitest.CallForTest(t, ownerID), func(tx docstore.TenantReadTx) error {
		if _, err := store.sharedDetail(t.Context(), tx, ownerID, "bad/id"); !errors.Is(err, ErrUnsupported) {
			t.Fatalf("shared: %v", err)
		}
		_, failure := store.scopedSpeech(tx, ownerID, mcpoauth.ReadQuery{ID: "note"}, budget)
		if reply, ok := errors.AsType[*apix.Error](failure); !ok || reply.Status != 503 || reply.Header["Retry-After"] == "" {
			t.Fatalf("scoped search: %v", failure)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}
