package reviewstore_test

import (
	"maps"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
)

func TestJournalCountsHiddenChanges(t *testing.T) {
	b := openJournal(t)
	reg := prometheus.NewRegistry()
	if err := b.store.CountHidden(reg); err != nil {
		t.Fatal(err)
	}
	// Each check reads the change since the last one.
	var before map[string]float64
	expect := func(name string, want map[string]float64) {
		t.Helper()
		families, err := reg.Gather()
		if err != nil || len(families) != 1 || families[0].GetName() != "omi_apid_review_changes_hidden_total" {
			t.Fatalf("%s: families %v, err %v", name, families, err)
		}
		now, grew := map[string]float64{}, map[string]float64{}
		for _, m := range families[0].Metric {
			if len(m.Label) != 1 || m.Label[0].GetName() != "cause" {
				t.Fatalf("%s: labels %v", name, m.Label)
			}
			cause := m.Label[0].GetValue()
			now[cause] = m.GetCounter().GetValue()
			grew[cause] = now[cause] - before[cause]
		}
		all := map[string]float64{"removed_recording": 0, "later_deletion": 0, "unverifiable_card": 0}
		maps.Copy(all, want)
		if !maps.Equal(grew, all) {
			t.Errorf("%s: %v, want %v", name, grew, all)
		}
		before = now
	}
	expect("start", nil)

	b.card(t, "card", "left", "right")
	b.card(t, "whole", "a", "b")
	b.row(t, journalOwner, "old", b.now, seal(t, b.correction(t, "card", "old", "left", 0, "Red kite", "Red balloon")))
	b.row(t, journalOwner, "kept", b.now, seal(t, b.correction(t, "card", "kept", "right", 1, "Blue sail", "Blue boat")))
	b.row(t, journalOwner, "absent", b.now, seal(t, b.correction(t, "absent", "absent", "a", 0, "Red kite", "Red balloon")))
	title := b.correction(t, "whole", "title", "", 0, "Before", "After")
	delete(title, "transcript_overlay")
	fixtureValue[map[string]any](t, title["change"])["edit_kind"] = "title"
	b.row(t, journalOwner, "title", b.now, seal(t, title))
	b.answer(t)
	expect("no deletion", map[string]float64{"unverifiable_card": 1})

	b.seed(t, journalRoot+"deleted_conversations/card-one", map[string]any{"deleted_at": b.now.Add(-48 * time.Hour)})
	b.answer(t)
	expect("an earlier deletion", map[string]float64{"removed_recording": 1, "unverifiable_card": 1})

	b.seed(t, journalRoot+"deleted_conversations/other", map[string]any{"deleted_at": b.now})
	b.answer(t)
	expect("a later deletion", map[string]float64{"removed_recording": 1, "unverifiable_card": 1, "later_deletion": 1})

	// Every recording of the card is gone, so none of it can be shown.
	b.seed(t, journalRoot+"deleted_conversations/card-two", map[string]any{"deleted_at": b.now})
	b.answer(t)
	expect("all of a card removed", map[string]float64{"removed_recording": 2, "unverifiable_card": 1, "later_deletion": 1})
}
