package docstore_test

import (
	"fmt"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestGoneConversationsFollowsMerges(t *testing.T) {
	t.Parallel()
	b := open(t)
	write := func(path string, row map[string]any) {
		if _, err := b.Raw.Doc("users/reader/"+path).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	gone := func(ids ...string) map[string]bool {
		var got map[string]bool
		err := b.Store.ReadTenant(t.Context(), &alive{tenant: "reader"}, func(tx docstore.TenantReadTx) error {
			var err error
			got, err = tx.GoneConversations(ids)
			return err
		})
		if err != nil {
			t.Fatal(err)
		}
		return got
	}
	merged := func(into string) map[string]any { return map[string]any{"deleted": true, "sync_merged_into": into} }
	write("conversations/kept", map[string]any{"id": "kept"})
	write("conversations/removed", map[string]any{"deleted": true})
	if got := gone("kept", "removed"); got["removed"] {
		t.Errorf("no marker at all, so nothing was deleted: %v", got)
	}
	marker := "deleted_conversations/"
	write(marker+"gone", map[string]any{"conversation_id": "gone"})
	write("conversations/alias", map[string]any{"id": "other-id"})
	write(marker+"other-id", map[string]any{"conversation_id": "other-id"})
	for _, target := range []string{"kept", "gone"} {
		write("conversations/sync-"+target, merged(target))
		write("conversations/refined-"+target, merged(target))
		write(marker+"refined-"+target, map[string]any{"absorbed_by_refinement": true})
		write(marker+"hand-"+target, map[string]any{"conversation_id": "x", "sync_merged_into": target})
		write("conversations/twice-"+target, merged("sync-"+target))
	}
	write("conversations/loop-a", merged("loop-b"))
	write("conversations/loop-b", merged("loop-a"))
	want := map[string]bool{
		"kept": false, "removed": true, "gone": true, "alias": true, "never-stored": false, "loop-a": false,
		"sync-kept": false, "refined-kept": false, "hand-kept": false, "twice-kept": false,
		"sync-gone": true, "refined-gone": true, "hand-gone": true, "twice-gone": true,
	}
	ids := []string{"a/b", "__x__"}
	for id := range want {
		ids = append(ids, id)
	}
	for i := range 150 { // More than one batch.
		ids = append(ids, fmt.Sprintf("filler%d", i))
	}
	got := gone(ids...)
	for id, deleted := range want {
		if got[id] != deleted {
			t.Errorf("%s: gone %v, want %v", id, got[id], deleted)
		}
	}
}
