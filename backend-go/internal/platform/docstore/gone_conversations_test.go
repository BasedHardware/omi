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
	look := func(ids ...string) (got, missing map[string]bool) {
		err := b.Store.ReadTenant(t.Context(), &alive{tenant: "reader"}, func(tx docstore.TenantReadTx) error {
			var err error
			got, missing, err = tx.GoneConversations(ids)
			return err
		})
		if err != nil {
			t.Fatal(err)
		}
		return got, missing
	}
	merged := func(into string) map[string]any { return map[string]any{"deleted": true, "sync_merged_into": into} }
	write("conversations/kept", map[string]any{"id": "kept"})
	write("conversations/removed", map[string]any{"deleted": true})
	if got, missing := look("kept", "removed", "never-stored"); got["removed"] || missing["never-stored"] {
		t.Errorf("no marker at all, so nothing was deleted: %v %v", got, missing)
	}
	for id, row := range map[string]map[string]any{
		"early": {"pre_pairing_quarantined": true}, "earlier": {"home_hidden_reason": "pre_account_untrusted_capture"},
	} {
		write("conversations/"+id, row)
		if got, _ := look("kept", id); got["kept"] || !got[id] {
			t.Errorf("only %s may be someone else's: %v", id, got)
		}
		write("conversations/"+id, map[string]any{"id": id})
		if got, _ := look("kept", "removed", id); got[id] || got["removed"] {
			t.Errorf("%s was opened again: %v", id, got)
		}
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
	write("conversations/early", map[string]any{"deleted": true, "sync_merged_into": "kept", "pre_pairing_quarantined": true})
	write("conversations/early-later", merged("early"))
	for i := range 20 {
		write(fmt.Sprintf("conversations/chain%d", i), merged(fmt.Sprintf("chain%d", i+1)))
	}
	write("conversations/chain20", map[string]any{"id": "chain20"})
	write("conversations/lost", merged("nowhere"))
	write("conversations/loop-a", merged("loop-b"))
	write("conversations/loop-b", merged("loop-a"))
	want := map[string]bool{
		"kept": false, "removed": true, "gone": true, "alias": true, "never-stored": false, "loop-a": true,
		"early": true, "early-later": true, "chain0": true, "chain10": false, "lost": false,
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
	got, missing := look(ids...)
	for id, deleted := range want {
		if got[id] != deleted {
			t.Errorf("%s: gone %v, want %v", id, got[id], deleted)
		}
		if lost := id == "never-stored" || id == "lost"; missing[id] != lost {
			t.Errorf("%s: missing %v, want %v", id, missing[id], lost)
		}
	}
}
