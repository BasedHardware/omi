package docstore_test

import (
	"context"
	"errors"
	"fmt"
	"maps"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestDeletedConversations(t *testing.T) {
	b := open(t)
	store, reads := meteredStore(t, b)
	ids := []string{"deleted", "deleted"}
	// Firestore does store these unusual IDs.
	ids = append(ids, "__", "___", "__x", "x__", "...", "a#b", strings.Repeat("x", 1500))
	for i := range 210 {
		ids = append(ids, fmt.Sprintf("live-%03d", i))
	}
	ids = append(ids, "zz-merged", "foreign")
	for path, row := range map[string]map[string]any{
		"owner/deleted_conversations/deleted":   {},
		"owner/deleted_conversations/zz-merged": {"sync_merged_into": "live-000"},
		"other/deleted_conversations/foreign":   {},
	} {
		if _, err := b.Raw.Doc("users/"+path).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	err := store.ReadTenant(t.Context(), &alive{tenant: "owner"}, func(tx docstore.TenantReadTx) error {
		if deleted, err := tx.DeletedConversations(nil); err != nil || len(deleted) != 0 {
			t.Errorf("no conversations: %v %v", deleted, err)
		}
		tooMany := make([]string, 5001)
		for i := range tooMany {
			tooMany[i] = fmt.Sprintf("many-%04d", i)
		}
		if deleted, err := tx.DeletedConversations(tooMany); err == nil || deleted != nil {
			t.Errorf("too many conversations: %v %v", deleted, err)
		}
		// Firestore stores no document under these IDs.
		invalid := []string{"", ".", "..", "a/b", "____", "__reserved__", strings.Repeat("x", 1501), "\xff"}
		deleted, readErr := tx.DeletedConversations(append(invalid, ids...))
		for _, id := range invalid {
			if _, known := deleted[id]; known {
				t.Errorf("%q: checked", id)
			}
		}
		for _, id := range ids {
			if got, known := deleted[id]; !known || got != (id == "deleted" || id == "zz-merged") {
				t.Errorf("%s: deleted=%v known=%v", id, got, known)
			}
		}
		return readErr
	})
	want := map[string]int{
		"account_deletions:not_found":        1,
		"users/deleted_conversations:lookup": 2, "users/deleted_conversations:not_found": 218,
	}
	if err != nil || !maps.Equal(reads, want) {
		t.Fatalf("reads %v, err %v", reads, err)
	}
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	err = store.ReadTenant(ctx, &alive{tenant: "owner"}, func(tx docstore.TenantReadTx) error {
		cancel()
		deleted, readErr := tx.DeletedConversations([]string{"live"})
		if newest, newestErr := tx.NewestDeletion(); newest != nil || !errors.Is(newestErr, docstore.ErrDeletionsUnread) {
			t.Errorf("unreadable newest marker: %v %v", newest, newestErr)
		}
		if deleted != nil {
			t.Errorf("unreadable marker: %v", deleted)
		}
		return readErr
	})
	if !errors.Is(err, docstore.ErrDeletionsUnread) {
		t.Errorf("an unreadable marker returned %v", err)
	}
}

func TestNewestDeletion(t *testing.T) {
	b := open(t)
	store, reads := meteredStore(t, b)
	newest := func() (paths []string) {
		t.Helper()
		clear(reads)
		err := store.ReadTenant(t.Context(), &alive{tenant: "owner"}, func(tx docstore.TenantReadTx) error {
			rows, err := tx.NewestDeletion()
			for _, row := range rows {
				paths = append(paths, row.Path)
			}
			return err
		})
		total := 0
		for _, count := range reads {
			total += count
		}
		if err != nil || total != 2 {
			t.Errorf("reads %v, err %v", reads, err)
		}
		return paths
	}
	day := time.Date(2026, 12, 11, 8, 0, 0, 0, time.UTC)
	mark := func(owner, id string, at time.Time) {
		t.Helper()
		if _, err := b.Raw.Doc("users/"+owner+"/deleted_conversations/"+id).Set(t.Context(), map[string]any{"deleted_at": at}); err != nil {
			t.Fatal(err)
		}
	}
	mark("other", "foreign", day.Add(time.Hour))
	if got := newest(); got != nil {
		t.Errorf("no deletion: %v", got)
	}
	mark("owner", "a-newest", day)
	mark("owner", "b-newest", day)
	mark("owner", "z-older", day.Add(-time.Hour))
	// Equal times follow the field's direction, as the index of deleted_at alone stores them.
	if got, want := newest(), []string{"users/owner/deleted_conversations/b-newest"}; !slices.Equal(got, want) {
		t.Errorf("newest = %v, want %v", got, want)
	}
}

func TestDeletedSet(t *testing.T) {
	set := docstore.DeletedSet{"gone": true, "merged": true, "live": false}
	for ids, want := range map[string]bool{
		"gone": true, "gone merged": true, "gone a/b": true, "a/b gone": true,
		"": false, "live": false, "gone live": false, "live gone": false, "a/b": false, "a/b live": false,
	} {
		if got := set.All(strings.Split(ids, " ")); got != want {
			t.Errorf("%q: all deleted = %v", ids, got)
		}
	}
	if set.All(nil) || !set.Names([]string{"a/b", "live"}) || set.Names([]string{"a/b"}) || set.Names(nil) {
		t.Error("an ID that is no conversation counts")
	}
}

func TestPageDeletionReadCost(t *testing.T) {
	b := open(t)
	ids := make([]string, 61)
	for i := range ids {
		ids[i] = fmt.Sprintf("c%03d", i)
	}
	for _, tc := range []struct {
		n, want int
		marker  bool
	}{{0, 0, false}, {9, 9, false}, {10, 1, false}, {61, 1, false}, {61, 4, true}} {
		if tc.marker {
			if _, err := b.Raw.Doc("users/owner/deleted_conversations/c060").Set(t.Context(), map[string]any{"legacy": true}); err != nil {
				t.Fatal(err)
			}
		}
		err := b.Store.FencedRead(t.Context(), &alive{tenant: "owner"}, "owner", func(tx *docstore.Tx) error {
			gone, reads, err := tx.PageDeletions(append(ids[:tc.n:tc.n], ids[:tc.n]...))
			if reads != tc.want || gone["c060"] != tc.marker {
				t.Errorf("%+v: reads %d gone %v", tc, reads, gone)
			}
			return err
		})
		if err != nil {
			t.Fatal(err)
		}
	}
}

func TestPageDeletionUnstorable(t *testing.T) {
	b := open(t)
	for _, id := range []string{"a/b", ".", "..", "__x__", strings.Repeat("x", 1501)} {
		err := b.Store.ReadTenant(t.Context(), &alive{tenant: "owner"}, func(tx docstore.TenantReadTx) error {
			_, e := tx.PageDeletions([]string{id})
			return e
		})
		if !errors.Is(err, docstore.ErrDeletionsUnread) {
			t.Errorf("source %.10q: %v", id, err)
		}
	}
}
