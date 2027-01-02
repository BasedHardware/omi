package docstore_test

import (
	"errors"
	"fmt"
	"maps"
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
		"undecoded": {"_recovery_transcript_decoded": false}, "decoded": {"_recovery_transcript_decoded": true},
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
		"live": "", "missing": "", "owned": "", "alias-live": "", "to-live": "", "to-to-live": "", "hop-02": "", "decoded": "",
		"gone": "removed hidden", "held-off": "removed hidden", "kept": "removed", "into": "removed", "a/b": "removed hidden", "": "removed hidden",
		"locked": "hidden restricted", "to-locked": "hidden restricted", "locked-to-live": "hidden restricted",
	}
	for _, id := range []string{"held", "deleted-row", "cut", "moved-claims", "foreign-row", "alias-gone", "alias-invalid",
		"undecoded", "to-held", "held-to-live", "to-marked", "to-missing", "loop-a", "loop-b", "hop-01"} {
		want[id] = "hidden restricted"
	}
	checkStates(t, b.Store, want)
}

// checkStates asks for every conversation alone and then for all at once: what else is in a call
// must not change an answer.
func checkStates(t *testing.T, store *docstore.Store, want map[string]string) {
	t.Helper()
	all := slices.Collect(maps.Keys(want))
	calls := [][]string{all}
	for _, id := range all {
		calls = append(calls, []string{id, id})
	}
	for _, ids := range calls {
		if err := store.ReadTenant(t.Context(), &alive{tenant: "owner"}, func(tx docstore.TenantReadTx) error {
			states, err := tx.SourceStates(ids, sourceRule())
			for _, id := range ids {
				if got := stateText(states, id); err == nil && got != want[id] {
					t.Errorf("%q among %d = %q, want %q", id, len(ids), got, want[id])
				}
			}
			return err
		}); err != nil {
			t.Fatal(ids, err)
		}
	}
}

func stateText(states docstore.SourceStates, id string) string {
	var set []string
	if states.Removed(id) {
		set = append(set, "removed")
	}
	if states.Hidden(id) {
		set = append(set, "hidden")
	}
	if states.Restricted(id) {
		set = append(set, "restricted")
	}
	return strings.Join(set, " ")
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

// Each conversation of a chain is also asked for itself, so its merge target is already read.
func TestSourceStatesReadsAMergeChainOnce(t *testing.T) {
	b := open(t)
	store, reads := meteredStore(t, b)
	b.SetAll(t, map[string]map[string]any{
		"users/owner/conversations/a": {"deleted": true, "sync_merged_into": "b"},
		"users/owner/conversations/b": {"deleted": true, "sync_merged_into": "c"},
		"users/owner/conversations/c": {"deleted": true, "sync_merged_into": "d"},
		"users/owner/conversations/d": {"title": "x"},
	})
	if err := store.ReadTenant(t.Context(), &alive{tenant: "owner"}, func(tx docstore.TenantReadTx) error {
		ids := []string{"a", "b", "c", "d"}
		states, err := tx.SourceStates(ids, sourceRule())
		for _, id := range ids {
			if got := stateText(states, id); got != "" {
				t.Errorf("%s = %q", id, got)
			}
		}
		return err
	}); err != nil {
		t.Fatal(err)
	}
	total := 0
	for _, n := range reads {
		total += n
	}
	if total != 1+4+4 { // The owner's fence, four markers and four conversations.
		t.Errorf("%d reads: %v", total, reads)
	}
}
