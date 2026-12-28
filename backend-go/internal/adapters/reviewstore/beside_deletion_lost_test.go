package reviewstore_test

import (
	"slices"
	"strconv"
	"testing"
	"time"
)

// Nothing says what was deleted beside a conversation that is stored no longer, or on a recording that is. So each change
// from before the last deletion counts, and all of them while a deletion still has to be compared with that conversation.
func TestJournalOfWhatIsStoredNoLonger(t *testing.T) {
	merge := func(b *besideJournal, field string, value any) {
		b.seed(t, "users/"+journalOwner+"/deleted_conversations/merged", map[string]any{"deleted_at": b.deleted.Add(72 * time.Hour), field: value})
	}
	open := func(b *besideJournal, check map[string]any) {
		check["until"] = b.deleted
		b.seed(t, "users/"+journalOwner+"/deleted_conversations/elsewhere", map[string]any{"deleted_at": b.deleted, "v3_beside_unchecked": check})
	}
	for name, tc := range map[string]struct {
		change    func(b *besideJournal)
		want      []string
		recording bool // Also when only its recording is stored no longer.
	}{
		"a merge since then is no deletion":    {func(b *besideJournal) { merge(b, "sync_merged_into", "other") }, newChanges, true},
		"nor is one that kept it":              {func(b *besideJournal) { merge(b, "kept_by_merge", true) }, newChanges, true},
		"only merges":                          {func(b *besideJournal) { b.marker["sync_merged_into"] = "other"; merge(b, "sync_merged_into", "other") }, allChanges, true},
		"a deletion is to be compared with it": {func(b *besideJournal) { open(b, map[string]any{"left": []any{"kept"}}) }, []string{}, true},
		"with another one":                     {func(b *besideJournal) { open(b, map[string]any{"left": []any{"other"}}) }, newChanges, true},
		"with nobody knows whom yet":           {func(b *besideJournal) { open(b, map[string]any{"start": b.said(900), "end": b.said(960)}) }, []string{}, false},
		"with it, but a merge took what it was": {func(b *besideJournal) {
			b.marker["v3_beside_unchecked"] = map[string]any{"left": []any{"kept"}, "until": b.deleted}
			b.marker["kept_by_merge"] = true
		}, allChanges, true},
	} {
		for _, stored := range []bool{false, true} {
			if stored && !tc.recording {
				continue
			}
			t.Run(name+", stored "+strconv.FormatBool(stored), func(t *testing.T) {
				b := openBesideJournal(t)
				b.card = nil
				if stored {
					b.card = map[string]any{"v3_recording_ids": []any{"lost"}, "started_at": b.said(0), "finished_at": b.said(60)}
				}
				tc.change(&b)
				b.write(t)
				if got, _ := b.shown(t); !slices.Equal(got, tc.want) {
					t.Errorf("shown = %v, want %v", got, tc.want)
				}
			})
		}
	}
}
