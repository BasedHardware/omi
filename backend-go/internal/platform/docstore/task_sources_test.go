package docstore_test

import (
	"errors"
	"fmt"
	"slices"
	"strings"
	"testing"

	"google.golang.org/grpc/codes"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func sourceRule() docstore.SourceRule {
	return docstore.SourceRule{Fields: []string{"held"}, Hidden: func(row map[string]any) bool { return row["held"] == true }}
}

func TestSourceStates(t *testing.T) {
	b := open(t)
	rows := map[string]map[string]any{
		"live": {"title": "x"}, "held": {"held": true}, "locked": {"is_locked": true}, "deleted-row": {"deleted": true},
		"cut": {"deleted_spans": []any{map[string]any{"start": 1}}}, "moved-claims": {"v3_claims_transferred_to": "live"},
		"foreign-row": {"owner_uid": "other"}, "owned": {"owner_uid": "owner", "id": "owned"},
		"alias-live": {"id": "old-live"}, "alias-gone": {"id": "old-gone"}, "alias-invalid": {"id": "a/b"},
		// A merge keeps its own deleted flag. The state is that of the conversation that holds the words.
		"to-live": {"deleted": true, "sync_merged_into": "live"}, "to-to-live": {"deleted": true, "sync_merged_into": "to-live"},
		"to-locked": {"deleted": true, "sync_merged_into": "locked"}, "locked-to-live": {"is_locked": true, "sync_merged_into": "live"},
		"to-held": {"sync_merged_into": "held"}, "held-to-live": {"held": true, "sync_merged_into": "live"},
		"to-marked": {"sync_merged_into": "kept"}, "to-missing": {"sync_merged_into": "missing"},
		"loop-a": {"sync_merged_into": "loop-b"}, "loop-b": {"sync_merged_into": "loop-a"},
	}
	for i := range 18 {
		rows[fmt.Sprintf("hop-%02d", i)] = map[string]any{"sync_merged_into": fmt.Sprintf("hop-%02d", i+1)}
	}
	rows["hop-18"] = map[string]any{}
	documents := map[string]map[string]any{
		"users/owner/deleted_conversations/gone":     {},
		"users/owner/deleted_conversations/held-off": {"legal_hold_deferred": true},
		"users/owner/deleted_conversations/kept":     {"kept_by_merge": true},
		"users/owner/deleted_conversations/into":     {"sync_merged_into": "gone"},
		"users/owner/deleted_conversations/old-gone": {},
		"users/other/deleted_conversations/live":     {},
	}
	for id, row := range rows {
		documents["users/owner/conversations/"+id] = row
	}
	b.SetAll(t, documents)
	want := map[string]string{
		"live": "", "missing": "", "owned": "", "alias-live": "", "to-live": "", "to-to-live": "", "hop-02": "",
		"gone": "removed hidden", "held-off": "removed hidden", "kept": "removed", "into": "removed", "a/b": "removed hidden", "": "removed hidden",
		"locked": "hidden restricted", "to-locked": "hidden restricted", "locked-to-live": "hidden restricted",
	}
	for _, id := range []string{"held", "deleted-row", "cut", "moved-claims", "foreign-row", "alias-gone", "alias-invalid",
		"to-held", "held-to-live", "to-marked", "to-missing", "loop-a", "loop-b", "hop-01"} {
		want[id] = "hidden restricted"
	}
	// Each chain needs its own check, or the hops of a longer one would be seen already.
	for id, expected := range want {
		err := b.Store.ReadTenant(t.Context(), &alive{tenant: "owner"}, func(tx docstore.TenantReadTx) error {
			states, err := tx.SourceStates([]string{id, id}, sourceRule())
			var got []string
			for name, set := range map[string]bool{"removed": states.Removed(id), "hidden": states.Hidden(id), "restricted": states.Restricted(id)} {
				if set {
					got = append(got, name)
				}
			}
			slices.SortFunc(got, func(a, b string) int {
				return strings.Index("removed hidden restricted", a) - strings.Index("removed hidden restricted", b)
			})
			if text := strings.Join(got, " "); text != expected {
				t.Errorf("%q = %q, want %q", id, text, expected)
			}
			return err
		})
		if err != nil {
			t.Fatal(id, err)
		}
	}
}

func TestSourceStatesFailClosed(t *testing.T) {
	b := open(t)
	b.SetAll(t, map[string]map[string]any{"users/owner/conversations/merged": {"sync_merged_into": "target"}})
	for name, path := range map[string]string{
		"marker": "/deleted_conversations/merged", "conversation": "/conversations/merged",
		"target marker": "/deleted_conversations/target", "target": "/documents/users/owner/conversations/target",
	} {
		err := b.Refusing(t, codes.PermissionDenied, path).ReadTenant(t.Context(), &alive{tenant: "owner"}, func(tx docstore.TenantReadTx) error {
			_, err := tx.SourceStates([]string{"merged"}, sourceRule())
			return err
		})
		if !errors.Is(err, docstore.ErrDeletionsUnread) {
			t.Errorf("%s unread: %v", name, err)
		}
	}
}

func TestSourceStatesReadsEachConversationOnce(t *testing.T) {
	b := open(t)
	store, reads := meteredStore(t, b)
	documents := map[string]map[string]any{"users/owner/deleted_conversations/gone": {}}
	ids := []string{"gone", "gone"}
	for i := range 65 {
		id := fmt.Sprintf("live-%02d", i)
		documents["users/owner/conversations/"+id] = map[string]any{"title": "x"}
		ids = append(ids, id, id)
	}
	b.SetAll(t, documents)
	if err := store.ReadTenant(t.Context(), &alive{tenant: "owner"}, func(tx docstore.TenantReadTx) error {
		_, err := tx.SourceStates(ids, sourceRule())
		return err
	}); err != nil {
		t.Fatal(err)
	}
	// The owner's fence, 66 markers and the 65 conversations without one.
	total := 0
	for _, n := range reads {
		total += n
	}
	if total != 1+66+65 {
		t.Errorf("%d reads: %v", total, reads)
	}
}
