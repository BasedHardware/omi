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

func TestCardLookaheadAndResumeAcrossFilteredRows(t *testing.T) {
	b := docstoretest.Open(t)
	s := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	for id, category := range map[string]string{"d": "sports", "c": "work", "b": "work", "a": "work"} {
		seedDetail(t, b, id, map[string]any{"discarded": false, "deleted": id == "c", "structured": map[string]any{"category": category, "title": "note"}})
	}
	read := func(cursor *string, cat string) (Cards, error) {
		return s.CardPage(t.Context(), call, conversations.Filter{Limit: 2}, []string{cat}, cursor, true, []byte("card-test"))
	}
	first, err := read(nil, "work")
	if err != nil || first.Consumed != 2 || !first.HasMore || first.NextCursor == "" || len(first.Rows) != 1 || first.Rows[0].ID != "b" {
		t.Fatalf("first %+v %v", first, err)
	}
	last, err := read(&first.NextCursor, "work")
	if err != nil || last.HasMore || last.NextCursor != "" || last.Consumed != 1 || len(last.Rows) != 1 || last.Rows[0].ID != "a" {
		t.Fatalf("last %+v %v", last, err)
	}
	if _, err = read(&first.NextCursor, "sports"); err == nil {
		t.Fatal("cursor accepted for another filter")
	}
	exact, err := s.CardPage(t.Context(), call, conversations.Filter{Limit: 3}, []string{"work"}, nil, true, []byte("card-test"))
	if err != nil || exact.HasMore || exact.NextCursor != "" || exact.Consumed != 3 {
		t.Fatalf("exact %+v %v", exact, err)
	}
}

func TestCardWindowRequiresRoomForProbe(t *testing.T) {
	b := docstoretest.Open(t)
	seedDetail(t, b, "only", nil)
	parent, err := docstore.Doc("users", ownerID)
	if err != nil {
		t.Fatal(err)
	}
	err = b.Store.FencedRead(t.Context(), apitest.CallForTest(t, ownerID), ownerID, func(tx *docstore.Tx) error {
		rows, truncated, scanErr := cardWindow(tx, parent, conversationScan(2, 0), 0, 1)
		if scanErr != nil {
			return scanErr
		}
		if !truncated || len(rows) != 1 {
			return errors.New("budget boundary mistaken for exhaustion")
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}
