package docstore_test

import (
	"context"
	"fmt"
	"maps"
	"strings"
	"testing"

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
		if readErr == nil || deleted != nil {
			t.Errorf("unreadable marker: %v %v", deleted, readErr)
		}
		return readErr
	})
	if err == nil {
		t.Error("an unreadable marker did not fail the read")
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
