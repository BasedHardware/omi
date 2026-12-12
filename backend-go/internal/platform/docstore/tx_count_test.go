package docstore_test

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestTxCountChildrenCountsMatchingDocumentsOfTheOwner(t *testing.T) {
	t.Parallel()
	b := open(t)
	for id, fields := range map[string]map[string]any{
		"a": {"folder_id": "f1", "discarded": false},
		"b": {"folder_id": "f1", "discarded": true},
		"c": {"folder_id": "f1", "discarded": false},
		"d": {"folder_id": "f2", "discarded": false},
	} {
		if _, err := b.Raw.Doc("users/owner/conversations/"+id).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	// Another account's documents in a collection of the same name are never counted.
	if _, err := b.Raw.Doc("users/other/conversations/z").Set(t.Context(), map[string]any{"folder_id": "f1", "discarded": false}); err != nil {
		t.Fatal(err)
	}
	if _, err := b.Raw.Doc("users/owner/folders/f1/members/m").Set(t.Context(), map[string]any{"kept": true}); err != nil {
		t.Fatal(err)
	}
	counts := map[string]int64{}
	err := b.Store.Fenced(t.Context(), &alive{tenant: "owner"}, "owner", func(tx *docstore.Tx) error {
		for name, query := range map[string]struct {
			parent     docstore.Ref
			collection string
			filters    []docstore.Filter
		}{
			"all":    {ref(t, "users", "owner"), "conversations", nil},
			"kept":   {ref(t, "users", "owner"), "conversations", []docstore.Filter{{Field: "folder_id", Operator: "==", Value: "f1"}, {Field: "discarded", Operator: "==", Value: false}}},
			"none":   {ref(t, "users", "owner"), "conversations", []docstore.Filter{{Field: "folder_id", Operator: "==", Value: "f9"}}},
			"absent": {ref(t, "users", "owner"), "nothing-here", nil},
			"nested": {ref(t, "users", "owner", "folders", "f1"), "members", nil},
		} {
			n, countErr := tx.CountChildren(t.Context(), query.parent, query.collection, query.filters...)
			if countErr != nil {
				return countErr
			}
			counts[name] = n
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	for name, want := range map[string]int64{"all": 4, "kept": 2, "none": 0, "absent": 0, "nested": 1} {
		if counts[name] != want {
			t.Errorf("%s: counted %d, want %d", name, counts[name], want)
		}
	}
}

func TestTxCountChildrenRefusesScopesOutsideTheFencedOwner(t *testing.T) {
	t.Parallel()
	b := open(t)
	if _, err := b.Raw.Doc("users/other/conversations/z").Set(t.Context(), map[string]any{"kept": true}); err != nil {
		t.Fatal(err)
	}
	for name, tc := range map[string]struct {
		parent     docstore.Ref
		collection string
		want       error
	}{
		"another owner":           {ref(t, "users", "other"), "conversations", docstore.ErrOwnerMismatch},
		"a root collection":       {ref(t, "catalog", "a"), "reviews", docstore.ErrPath},
		"the deletion marker":     {ref(t, docstore.MarkerCollection, "owner"), "x", docstore.ErrPath},
		"the zero reference":      {docstore.Ref{}, "conversations", docstore.ErrPath},
		"no collection":           {ref(t, "users", "owner"), "", docstore.ErrPath},
		"a collection path":       {ref(t, "users", "owner"), "folders/f1/members", docstore.ErrPath},
		"a dotted collection":     {ref(t, "users", "owner"), "..", docstore.ErrPath},
		"a path out of the owner": {ref(t, "users", "owner"), "../other/conversations", docstore.ErrPath},
	} {
		err := b.Store.Fenced(t.Context(), &alive{tenant: "owner"}, "owner", func(tx *docstore.Tx) error {
			n, countErr := tx.CountChildren(t.Context(), tc.parent, tc.collection)
			if n != 0 {
				t.Errorf("%s: counted %d documents outside the owner", name, n)
			}
			return countErr
		})
		if !errors.Is(err, tc.want) {
			t.Errorf("%s: %v, want %v", name, err, tc.want)
		}
	}
}

func TestTxCountChildrenTakesPartInItsTransaction(t *testing.T) {
	t.Parallel()
	b := open(t)
	ctx, cancel := context.WithTimeout(t.Context(), 25*time.Second)
	defer cancel()
	parent := ref(t, "users", "owner")
	folder := ref(t, "users", "owner", "folders", "f1")
	if _, err := b.Raw.Doc("users/owner/folders/f1").Set(ctx, map[string]any{"conversation_count": 0}); err != nil {
		t.Fatal(err)
	}
	if _, err := b.Raw.Doc("users/owner/conversations/a").Set(ctx, map[string]any{"folder_id": "f1"}); err != nil {
		t.Fatal(err)
	}
	// Two movers each add a member and store the recount. Both first attempts count before
	// either writes; if the count were outside the transaction, both would store 2 and the
	// folder would say 2 with three members.
	firstRead, secondRead := make(chan struct{}), make(chan struct{})
	type outcome struct {
		attempts int
		err      error
	}
	run := func(member string, counted chan<- struct{}, peer <-chan struct{}) outcome {
		attempts := 0
		added := ref(t, "users", "owner", "conversations", member)
		err := b.Store.Fenced(ctx, &alive{tenant: "owner"}, "owner", func(tx *docstore.Tx) error {
			attempts++
			n, countErr := tx.CountChildren(ctx, parent, "conversations", docstore.Filter{Field: "folder_id", Operator: "==", Value: "f1"})
			if countErr != nil {
				return countErr
			}
			if attempts == 1 {
				close(counted)
				select {
				case <-peer:
				case <-ctx.Done():
					return ctx.Err()
				}
			}
			if err := tx.Set(added, map[string]any{"folder_id": "f1"}); err != nil {
				return err
			}
			return tx.Update(folder, map[string]any{"conversation_count": n + 1})
		})
		return outcome{attempts: attempts, err: err}
	}
	done := make(chan outcome, 1)
	go func() { done <- run("b", firstRead, secondRead) }()
	second := run("c", secondRead, firstRead)
	first := <-done
	if first.err != nil || second.err != nil {
		t.Fatalf("both movers must commit: %+v, %+v", first, second)
	}
	stored, err := b.Raw.Doc("users/owner/folders/f1").Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if stored.Data()["conversation_count"] != int64(3) {
		t.Fatalf("the stored recount is %v with three members (attempts %d and %d): a count outside the transaction lost an update",
			stored.Data()["conversation_count"], first.attempts, second.attempts)
	}
}
