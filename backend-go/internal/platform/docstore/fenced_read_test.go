package docstore_test

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestFencedReadSeesDocumentsOnlyWhileTheMarkerAllowsAndNeverWrites(t *testing.T) {
	t.Parallel()
	b := open(t)
	if _, err := b.Raw.Doc("users/reader").Set(t.Context(), map[string]any{"text": "profile"}); err != nil {
		t.Fatal(err)
	}
	if _, err := b.Raw.Doc("users/deleting").Set(t.Context(), map[string]any{"text": "profile"}); err != nil {
		t.Fatal(err)
	}
	b.Mark(t, "deleting", map[string]any{"wipe_status": "pending"})

	var got note
	err := b.Store.FencedRead(t.Context(), &alive{tenant: "reader"}, "reader", func(tx *docstore.Tx) error {
		found, getErr := tx.Get(ref(t, "users", "reader"), &got)
		if getErr == nil && !found {
			t.Error("the profile was not found")
		}
		return getErr
	})
	if err != nil || got.Text != "profile" {
		t.Fatalf("read = %+v, %v", got, err)
	}

	called := false
	err = b.Store.FencedRead(t.Context(), &alive{tenant: "deleting"}, "deleting", func(*docstore.Tx) error {
		called = true
		return nil
	})
	if !errors.Is(err, docstore.ErrOwnerDeleting) || called {
		t.Fatalf("a deleting owner must be refused before fn runs: err=%v called=%v", err, called)
	}

	written := ref(t, "users", "reader", "notes", "n1")
	err = b.Store.FencedRead(t.Context(), &alive{tenant: "reader"}, "reader", func(tx *docstore.Tx) error {
		return tx.Set(written, note{Text: "must not land"})
	})
	if err == nil {
		t.Fatal("a write inside a read-only fenced transaction must fail")
	}
	snapshot, err := b.Raw.Doc("users/reader/notes/n1").Get(t.Context())
	if snapshot.Exists() || err == nil {
		t.Fatalf("the refused write landed: exists=%v err=%v", snapshot.Exists(), err)
	}

	ended := &alive{tenant: "reader"}
	ended.ended.Store(true)
	if err := b.Store.FencedRead(t.Context(), ended, "reader", func(*docstore.Tx) error { return nil }); !errors.Is(err, errEnded) {
		t.Fatalf("an ended guard must be refused, got %v", err)
	}
}
