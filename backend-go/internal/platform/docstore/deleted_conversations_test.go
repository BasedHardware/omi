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
	newest := func(want int) (paths []string) {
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
		if err != nil || total != want {
			t.Errorf("reads %v, want %d, err %v", reads, want, err)
		}
		return paths
	}
	day := time.Date(2026, 12, 11, 8, 0, 0, 0, time.UTC)
	mark := func(owner, id string, at time.Time, fields map[string]any) {
		t.Helper()
		row := map[string]any{"deleted_at": at}
		maps.Copy(row, fields)
		if _, err := b.Raw.Doc("users/"+owner+"/deleted_conversations/"+id).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	mark("other", "foreign", day.Add(time.Hour), nil)
	if got := newest(2); got != nil {
		t.Errorf("no deletion: %v", got)
	}
	mark("owner", "merge", day.Add(time.Hour), map[string]any{"kept_by_merge": true})
	mark("owner", "smart-merge", day.Add(time.Hour), map[string]any{"sync_merged_into": "target"})
	if got := newest(3); got != nil {
		t.Errorf("only merges: %v", got)
	}
	mark("owner", "a-newest", day, nil)
	mark("owner", "b-newest", day, nil)
	mark("owner", "z-older", day.Add(-time.Hour), nil)
	// Equal times follow the field's direction, as the index of deleted_at alone stores them.
	expect := func(reads int, id string) {
		t.Helper()
		if got, want := newest(reads), []string{"users/owner/deleted_conversations/" + id}; !slices.Equal(got, want) {
			t.Errorf("newest = %v, want %v", got, want)
		}
	}
	expect(6, "b-newest")
	// A field that cannot be read is no proof of a merge.
	mark("owner", "odd-kept", day.Add(2*time.Hour), map[string]any{"kept_by_merge": "yes"})
	expect(7, "odd-kept")
	mark("owner", "odd-into", day.Add(3*time.Hour), map[string]any{"kept_by_merge": true, "sync_merged_into": 7})
	expect(8, "odd-into")
	for i := range 10 {
		mark("owner", fmt.Sprintf("later-%d", i), day.Add(time.Duration(4+i)*time.Hour), map[string]any{"sync_merged_into": "target"})
		if i == 8 {
			expect(11, "odd-into")
		}
	}
	// Nothing past a full page is known, so its latest marker answers.
	expect(11, "later-9")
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
