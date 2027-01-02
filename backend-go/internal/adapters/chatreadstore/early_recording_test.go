package chatreadstore

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// Like a deleted one, a recording with the pre-pairing mark is no link in an answer.
func TestAnswerLinksOnlyToRecordingsThatOpen(t *testing.T) {
	b := docstoretest.Open(t)
	for path, data := range map[string]Row{
		"conversations/early":     {"id": "early", "pre_pairing_quarantined": true},
		"conversations/withdrawn": {"id": "withdrawn", "v3_owner_deleted": true},
		"conversations/later":     {"id": "later", "v3_owner_deleted": false},
		"messages/m":              {"id": "m", "created_at": int64(1), "plugin_id": nil, "memories_id": []string{"early", "withdrawn", "later"}},
	} {
		if _, err := b.Raw.Doc("users/u/"+path).Set(t.Context(), data); err != nil {
			t.Fatal(err)
		}
	}
	err := Bind(b.Store.ReadTenant)(t.Context(), owner("u"), func(s Snapshot) error {
		rows, _, err := s.History("", "", 10, 0)
		if err != nil {
			return err
		}
		links := optional[[]any](rows[0]["memories"])
		if len(links) != 1 || optional[string](optional[Row](links[0])["id"]) != "later" {
			t.Error(links)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}
