package chatreadstore

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// The message stays without its deleted conversation. A marker that cannot be read fails the page.
func TestDeletedConversationIsNotLinked(t *testing.T) {
	b := docstoretest.Open(t)
	for path, row := range map[string]Row{
		"messages/m":         {"id": "m", "created_at": int64(1), "plugin_id": nil, "memories_id": []string{"live", "gone", "gone", "absent"}},
		"messages/n":         {"id": "n", "created_at": int64(2), "plugin_id": nil, "memories_id": []string{"gone"}},
		"conversations/live": {"id": "live"}, "conversations/gone": {"id": "gone"},
		"deleted_conversations/gone": {"conversation_id": "gone"},
	} {
		if _, err := b.Raw.Doc("users/u/"+path).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	err := Bind(b.Store.ReadTenant)(t.Context(), owner("u"), func(s Snapshot) error {
		get, markers := s.Get, 0
		s.Get = func(path []string, dst any) (bool, error) {
			if path[0] == "deleted_conversations" {
				markers++
			}
			return get(path, dst)
		}
		rows, _, err := s.History("", "", 10, 0)
		if err != nil {
			return err
		}
		if len(rows) != 2 || len(optional[[]any](rows[0]["memories"])) != 0 || len(optional[[]any](rows[0]["memories_id"])) != 0 {
			t.Fatalf("deleted link: %v", rows)
		}
		linked := optional[[]any](rows[1]["memories"])
		if len(linked) != 1 || optional[Row](linked[0])["id"] != "live" || len(optional[[]any](rows[1]["memories_id"])) != 2 || markers != 3 {
			t.Errorf("links %v, %d marker reads", rows[1], markers)
		}
		unread := errors.New("unread")
		s.Get = func(path []string, dst any) (bool, error) {
			if path[0] == "deleted_conversations" {
				return false, unread
			}
			return get(path, dst)
		}
		if rows, _, err := s.History("", "", 10, 0); !errors.Is(err, unread) || rows != nil {
			t.Errorf("unread marker: %v %v", rows, err)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}
