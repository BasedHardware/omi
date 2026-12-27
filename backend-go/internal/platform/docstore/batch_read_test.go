package docstore_test

import (
	"context"
	"errors"
	"fmt"
	"maps"
	"os"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// An explicit emulator endpoint keeps the production accounting interceptors.
func meteredStore(t *testing.T, b docstoretest.Bench) (*docstore.Store, map[string]int) {
	t.Helper()
	host := os.Getenv(docstoretest.HostEnv)
	t.Setenv(docstoretest.HostEnv, "")
	project := strings.Split(b.Raw.Doc("users/owner").Path, "/")[1]
	reads := map[string]int{}
	store, err := docstore.Open(t.Context(), docstore.Config{Project: project, Emulator: host}, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    func(collection, kind, _ string, n int) { reads[collection+":"+kind] += n },
		Write:   func(string, string, string) { t.Error("unexpected write") },
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := store.Close(); err != nil {
			t.Error(err)
		}
	})
	return store, reads
}

func TestTenantGetMany(t *testing.T) {
	b := open(t)
	store, reads := meteredStore(t, b)
	for _, path := range []string{"owner/conversations/a", "owner/conversations/b", "other/conversations/c"} {
		if _, err := b.Raw.Doc("users/"+path).Set(t.Context(), map[string]any{"path": path}); err != nil {
			t.Fatal(err)
		}
	}
	err := store.ReadTenant(t.Context(), &alive{tenant: "owner"}, func(tx docstore.TenantReadTx) error {
		if rows, err := tx.GetMany("conversations", nil); err != nil || len(rows) != 0 {
			t.Errorf("empty: %v %v", rows, err)
		}
		for _, bad := range []string{"", ".", "..", "../other", "a/b"} {
			if _, err := tx.GetMany(bad, []string{"a"}); !errors.Is(err, docstore.ErrPath) {
				t.Errorf("collection %q: %v", bad, err)
			}
			if _, err := tx.GetMany("conversations", []string{"a", bad}); !errors.Is(err, docstore.ErrPath) {
				t.Errorf("id %q: %v", bad, err)
			}
		}
		rows, err := tx.GetMany("conversations", []string{"b", "c", "a", "b", "c"})
		if err != nil {
			return err
		}
		if len(rows) != 5 {
			t.Fatalf("got %d rows", len(rows))
		}
		for i, id := range []string{"b", "", "a", "b", ""} {
			row := rows[i]
			if id == "" {
				if row.Exists || row.Fields != nil || !row.UpdateTime.IsZero() {
					t.Errorf("missing: %+v", row)
				}
			} else if !row.Exists || row.Fields["path"] != "owner/conversations/"+id || row.UpdateTime.IsZero() {
				t.Errorf("row %d: %+v", i, row)
			}
		}
		rows[0].Fields["path"] = "edited"
		if rows[3].Fields["path"] == "edited" {
			t.Error("duplicate maps alias")
		}
		return nil
	})
	want := map[string]int{"account_deletions:not_found": 1, "users/conversations:lookup": 2, "users/conversations:not_found": 1}
	if err != nil || !maps.Equal(reads, want) {
		t.Fatalf("reads %v, err %v", reads, err)
	}
}

func everyRow(map[string]any) bool { return true }

// One batch reads documents of different collections in the fenced snapshot, in path order.
func TestTenantGetPaths(t *testing.T) {
	b := open(t)
	store, reads := meteredStore(t, b)
	for _, path := range []string{"owner/conversations/a", "owner/deleted_conversations/a", "other/deleted_conversations/b"} {
		if _, err := b.Raw.Doc("users/"+path).Set(t.Context(), map[string]any{"path": path}); err != nil {
			t.Fatal(err)
		}
	}
	err := store.ReadTenant(t.Context(), &alive{tenant: "owner"}, func(tx docstore.TenantReadTx) error {
		for _, bad := range []string{"", ".", "..", "a/b"} {
			if _, err := tx.GetPaths([]string{"conversations", "a"}, []string{"conversations", bad}); !errors.Is(err, docstore.ErrPath) {
				t.Errorf("id %q: %v", bad, err)
			}
		}
		rows, err := tx.GetPaths([]string{"deleted_conversations", "a"}, []string{"deleted_conversations", "b"}, []string{"conversations", "a"})
		if err != nil {
			return err
		}
		if len(rows) != 3 || rows[0].Fields["path"] != "owner/deleted_conversations/a" || rows[1].Exists || rows[2].Fields["path"] != "owner/conversations/a" {
			t.Errorf("rows %+v", rows)
		}
		return nil
	})
	want := map[string]int{"account_deletions:not_found": 1, "users/conversations:lookup": 1, "users/deleted_conversations:lookup": 1, "users/deleted_conversations:not_found": 1}
	if err != nil || !maps.Equal(reads, want) {
		t.Fatalf("reads %v, err %v", reads, err)
	}
}

// The masked read keeps the caller's order and duplicates across more ids than one
// query takes, returns no field outside the mask, and looks up each id it did not find.
func TestTenantGetMasked(t *testing.T) {
	b := open(t)
	store, reads := meteredStore(t, b)
	ids := make([]string, 0, 36)
	for i := range 35 {
		id := fmt.Sprintf("r%02d", i)
		ids = append(ids, id)
		owner := "owner"
		if i == 3 {
			owner = "other"
		}
		row := map[string]any{"path": id, "text": "private"}
		if _, err := b.Raw.Doc("users/"+owner+"/conversations/"+id).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	slices.Reverse(ids)
	ids = append(ids, "r07")
	err := store.ReadTenant(t.Context(), &alive{tenant: "owner"}, func(tx docstore.TenantReadTx) error {
		for _, bad := range []string{"", ".", "..", "a/b"} {
			if _, err := tx.GetMasked("conversations", []string{"r01", bad}, []string{"path"}); !errors.Is(err, docstore.ErrPath) {
				t.Errorf("id %q: %v", bad, err)
			}
		}
		if _, err := tx.GetMasked("conversations", ids, nil); !errors.Is(err, docstore.ErrPath) {
			t.Errorf("no mask: %v", err)
		}
		rows, err := tx.GetMasked("conversations", ids, []string{"path"})
		if err != nil {
			return err
		}
		if len(rows) != len(ids) {
			t.Fatalf("%d rows", len(rows))
		}
		for i, id := range ids {
			switch {
			case id == "r03":
				if rows[i].Exists || rows[i].Fields != nil {
					t.Errorf("another owner's row: %+v", rows[i])
				}
			case !rows[i].Exists || !maps.Equal(rows[i].Fields, map[string]any{"path": id}) || rows[i].UpdateTime.IsZero():
				t.Errorf("%s: %+v", id, rows[i])
			}
		}
		return nil
	})
	if err != nil || reads["users/conversations:query"] != 34 || reads["users/conversations:not_found"] != 1 {
		t.Fatalf("reads %v, err %v", reads, err)
	}
}

func TestReadGrantedActionItems(t *testing.T) {
	b := open(t)
	store, reads := meteredStore(t, b)
	ctx := t.Context()
	for _, path := range []string{"sender/action_items/a", "sender/action_items/private", "other/action_items/b", "sender/conversations/b"} {
		if _, err := b.Raw.Doc("users/"+path).Set(ctx, map[string]any{"path": path}); err != nil {
			t.Fatal(err)
		}
	}
	expired := errors.New("expired")
	grant := docstore.ActionItemGrant{Owner: "sender", TaskIDs: []string{"a", "b", "a"}}
	verify := func(_ context.Context, token string) (docstore.ActionItemGrant, error) {
		if token != "share" {
			return grant, expired
		}
		return grant, nil
	}
	if rows, err := store.ReadGrantedActionItems(ctx, "expired", verify, everyRow); !errors.Is(err, expired) || rows != nil {
		t.Fatalf("expired: %v %v", rows, err)
	}
	for _, bad := range []string{"", " ", ".", "..", "x/y", "../other"} {
		for _, field := range []string{"token", "owner", "task"} {
			token := "share"
			grant.Owner, grant.TaskIDs[1] = "sender", "b"
			switch field {
			case "token":
				token = bad
			case "owner":
				grant.Owner = bad
			case "task":
				grant.TaskIDs[1] = bad
			}
			if rows, err := store.ReadGrantedActionItems(ctx, token, verify, everyRow); !errors.Is(err, docstore.ErrPath) || rows != nil {
				t.Errorf("%s %q: %v %v", field, bad, rows, err)
			}
		}
	}
	grant.Owner = "sender"
	for _, ids := range [][]string{nil, strings.Split(strings.Repeat("a", 21), "")} {
		grant.TaskIDs = ids
		if _, err := store.ReadGrantedActionItems(ctx, "share", verify, everyRow); !errors.Is(err, docstore.ErrPath) {
			t.Errorf("size %d: %v", len(ids), err)
		}
	}
	if len(reads) != 0 {
		t.Fatalf("invalid grants read %v", reads)
	}
	grant.TaskIDs = []string{"a", "b", "a"}
	rows, err := store.ReadGrantedActionItems(ctx, "share", verify, everyRow)
	if err != nil || len(rows) != 3 || rows[0].Fields["path"] != "sender/action_items/a" || rows[1].Exists || !rows[2].Exists {
		t.Fatalf("rows %v err %v", rows, err)
	}
	b.Mark(t, "sender", map[string]any{"wipe_status": "pending"})
	if rows, err = store.ReadGrantedActionItems(ctx, "share", verify, everyRow); !errors.Is(err, docstore.ErrOwnerDeleting) || rows != nil {
		t.Fatalf("deleting: %v %v", rows, err)
	}
	want := map[string]int{"account_deletions:not_found": 1, "account_deletions:lookup": 1, "users/action_items:lookup": 1, "users/action_items:not_found": 1}
	if !maps.Equal(reads, want) {
		t.Fatalf("reads %v", reads)
	}
}

func TestReadGrantedActionItemsReadsOneMarkerPerSource(t *testing.T) {
	b := open(t)
	store, reads := meteredStore(t, b)
	for path, row := range map[string]map[string]any{
		"action_items/a":             {"conversation_id": "gone"},
		"action_items/b":             {"conversation_id": "gone"},
		"action_items/c":             {"conversation_id": "live"},
		"action_items/d":             {},
		"action_items/e":             {"conversation_id": "gone", "deleted": true},
		"deleted_conversations/gone": {},
	} {
		if _, err := b.Raw.Doc("users/sender/"+path).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	rows, err := store.ReadGrantedActionItems(t.Context(), "share", func(context.Context, string) (docstore.ActionItemGrant, error) {
		return docstore.ActionItemGrant{Owner: "sender", TaskIDs: []string{"a", "b", "c", "d", "e"}}, nil
	}, func(row map[string]any) bool { return row["deleted"] != true })
	if err != nil || rows[0].Exists || rows[1].Fields != nil || !rows[2].Exists || !rows[3].Exists || !rows[4].Exists {
		t.Fatalf("rows %v err %v", rows, err)
	}
	want := map[string]int{"account_deletions:not_found": 1, "users/action_items:lookup": 5, "users/deleted_conversations:lookup": 1, "users/deleted_conversations:not_found": 1}
	if !maps.Equal(reads, want) {
		t.Fatalf("reads %v, want %v", reads, want)
	}
}
