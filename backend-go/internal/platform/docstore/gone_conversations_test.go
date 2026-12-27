package docstore_test

import (
	"fmt"
	"testing"
	"time"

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
			got, missing, err = tx.GoneConversations(ids, time.Time{})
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
	if got, missing := look("kept", "removed", "never-stored"); got["kept"] || !got["removed"] || !missing["never-stored"] {
		t.Errorf("without any marker the rows decide: %v %v", got, missing)
	}
	for id, row := range map[string]map[string]any{
		"early": {"pre_pairing_quarantined": true}, "earlier": {"home_hidden_reason": "pre_account_untrusted_capture"},
	} {
		write("conversations/"+id, row)
		if got, _ := look("kept", id); got["kept"] || !got[id] {
			t.Errorf("only %s may be someone else's: %v", id, got)
		}
		write("conversations/"+id, map[string]any{"id": id})
		if got, _ := look("kept", "removed", id); got[id] || got["kept"] {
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
	write("conversations/self", merged("self"))
	// A merge by hand removed these rows. Only the merged conversation names them.
	for target, row := range map[string]map[string]any{"kept": {}, "gone": {}, "kept-later": {"deleted": true, "sync_merged_into": "kept"}} {
		row["external_data"] = map[string]any{"merge_metadata": map[string]any{
			"source_conversation_ids": []string{"source-" + target}, "earlier_source_ids": []string{"earlier-" + target},
			"joined_source_ids": []string{"joined-" + target},
		}}
		write("conversations/"+target, row)
		write(marker+"joined-"+target, map[string]any{"conversation_id": "x", "kept_by_merge": true})
	}
	// A deleted conversation lists a source of a live one too. The live one counts.
	write("conversations/twin", map[string]any{"deleted": true, "external_data": map[string]any{
		"merge_metadata": map[string]any{"joined_source_ids": []string{"source-kept"}},
	}})
	write(marker+"joined-nowhere", map[string]any{"conversation_id": "x", "kept_by_merge": true})
	want := map[string]bool{
		"kept": false, "removed": true, "gone": true, "alias": true, "never-stored": false, "loop-a": true,
		"early": true, "early-later": true, "chain0": true, "chain10": false, "lost": false,
		"sync-kept": false, "refined-kept": false, "hand-kept": false, "twice-kept": false,
		"sync-gone": true, "refined-gone": true, "hand-gone": true, "twice-gone": true, "self": true,
		"source-kept": false, "earlier-kept": false, "joined-kept": false, "joined-nowhere": true,
		"source-gone": true, "earlier-gone": true, "joined-gone": true,
		"source-kept-later": false, "earlier-kept-later": false, "joined-kept-later": false,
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

func TestGoneConversationsLooksOnlyAfterARemoval(t *testing.T) {
	t.Parallel()
	b := open(t)
	now := time.Now().UTC()
	cases := map[string]struct {
		records int
		record  map[string]any
		row     map[string]any
		gone    bool
	}{
		"nothing removed":       {},
		"removed before":        {records: 30, record: map[string]any{"deleted_at": now.Add(-48 * time.Hour)}},
		"merged since":          {records: 19, record: map[string]any{"deleted_at": now, "sync_merged_into": "x"}},
		"an empty recording":    {records: 1, record: map[string]any{"deleted_at": now, "empty_recording": true}},
		"removed since":         {records: 1, record: map[string]any{"deleted_at": now, "kept_by_merge": false}, gone: true},
		"too many to tell":      {records: 20, record: map[string]any{"deleted_at": now, "empty_recording": true}, gone: true},
		"a recording set aside": {row: map[string]any{"pre_pairing_quarantined": true}, gone: true},
		"another way of it":     {row: map[string]any{"home_hidden_reason": "pre_account_untrusted_capture"}, gone: true},
	}
	number := 0
	for name, c := range cases {
		number++
		owner := fmt.Sprintf("owner%d", number)
		write := func(path string, row map[string]any) {
			if _, err := b.Raw.Doc("users/"+owner+"/"+path).Set(t.Context(), row); err != nil {
				t.Fatal(err)
			}
		}
		for i := range c.records {
			write(fmt.Sprintf("deleted_conversations/other%d", i), c.record)
		}
		if c.row != nil {
			write("conversations/other", c.row)
		}
		write("conversations/removed", map[string]any{"deleted": true})
		for since, want := range map[time.Time]bool{now.Add(-time.Hour): c.gone, {}: true} {
			err := b.Store.ReadTenant(t.Context(), &alive{tenant: owner}, func(tx docstore.TenantReadTx) error {
				got, _, err := tx.GoneConversations([]string{"removed"}, since)
				if got["removed"] != want {
					t.Errorf("%s, since %v: gone %v, want %v", name, since, got["removed"], want)
				}
				return err
			})
			if err != nil {
				t.Fatal(err)
			}
		}
	}
}
