package batchconv

import (
	"encoding/json"
	"maps"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Rescued words of a live recording may only extend a card its owner already sees. The
// write itself checks the card, so words that fit none can't start a conversation.
func TestRescuedWordsJoinOnlyAFinishedCard(t *testing.T) {
	finished := map[string]any{"id": "card", "kind": "conversation", "v3_derived": true, "v3_notes_written": true,
		"home_hidden": false, "started_at": time.Unix(90, 0), "finished_at": time.Unix(110, 0)}
	claim := func(start, end int64) []any {
		return []any{map[string]any{"conversation_id": "card", "start": time.Unix(start, 0), "end": time.Unix(end, 0)}}
	}
	for name, tc := range map[string]struct {
		claims []any
		card   map[string]any
		after  time.Duration
		joins  bool
	}{
		"inside a finished card":    {claims: claim(90, 110), joins: true},
		"without speaker turns":     {claims: claim(90, 110), joins: true},
		"no card":                   {},
		"beside the card":           {claims: claim(90, 101)},
		"across the edge":           {claims: claim(90, 102)},
		"outside the card's time":   {claims: claim(90, 110), card: map[string]any{"finished_at": time.Unix(102, 0)}},
		"card gone":                 {claims: claim(90, 110), card: map[string]any{"id": "other"}},
		"deleted card":              {claims: claim(90, 110), card: map[string]any{"deleted": true}},
		"discarded card":            {claims: claim(90, 110), card: map[string]any{"discarded": true}},
		"card merged away":          {claims: claim(90, 110), card: map[string]any{"sync_merged_into": "other"}},
		"hidden card":               {claims: claim(90, 110), card: map[string]any{"home_hidden": true}},
		"open card":                 {claims: claim(90, 110), card: map[string]any{"v3_unlocked": true}},
		"card without notes":        {claims: claim(90, 110), card: map[string]any{"v3_notes_written": false}},
		"card the owner ended":      {claims: claim(90, 110), card: map[string]any{"manual_end": true}},
		"background card":           {claims: claim(90, 110), card: map[string]any{"kind": "background"}},
		"card that ended yesterday": {claims: claim(90, 110), after: 23 * time.Hour},
	} {
		t.Run(name, func(t *testing.T) {
			b := openV3(t)
			if tc.after == 0 {
				tc.after = 72 * time.Hour
			}
			b.writer.Clock = clock.Fixed{T: time.Unix(110, 0).Add(tc.after)}
			ops := map[string]int{}
			b.writer.Count = func(path, op string, n int) { ops[path+"/"+op] += n }
			live := liveRecording(90)
			live["finished_at"], live["claims"] = time.Unix(110, 0), tc.claims
			b.set(t, "live", live)
			card := maps.Clone(finished)
			maps.Copy(card, tc.card)
			b.set(t, value[string](card, "id"), card)
			b.initialize(t)
			first, late := sessionResult(b.row, 100, "first"), sessionResult(b.row, 101.5, "late")
			late.Metadata = json.RawMessage(`{"vendor_resend":"recovered"}`)
			left := 1
			if tc.joins {
				left = 0
			}
			b.flush(t, first, late)
			if text := b.text(t, "live"); !strings.Contains(text, "First") || strings.Contains(text, "Late") != tc.joins || ops["flush/rescue_left_out"] != left {
				t.Fatalf("text %q, left out %d", text, ops["flush/rescue_left_out"])
			}
			if !tc.joins {
				return
			}
			if name == "without speaker turns" {
				logical, err := decode(b.writer.Codec, testSessionOwner, b.fields(t, "live"))
				if err != nil {
					t.Fatal(err)
				}
				for _, line := range value[[]any](logical, transcriptField) {
					row := asMap(line)
					row["speaker_id_scope"] = rules.FallbackScope(value[string](row, "speaker_id_scope"))
				}
				b.set(t, "live", logical)
			}
			// Words already written stay when a later revision finds the card gone.
			b.set(t, "card", map[string]any{"id": "card", "deleted": true})
			b.row.Revision, b.row.FirstFlush = b.row.Revision+1, false
			b.flush(t, first, late)
			if text := b.text(t, "live"); !strings.Contains(text, "Late") || ops["flush/rescue_left_out"] != 0 {
				t.Fatalf("a later write left out the words: %q, %v", text, ops)
			}
		})
	}
}

func (b *v3Bench) text(t *testing.T, id string) string {
	t.Helper()
	logical, err := decode(b.writer.Codec, testSessionOwner, b.fields(t, id))
	if err != nil {
		t.Fatal(err)
	}
	var text []string
	for _, line := range value[[]any](logical, transcriptField) {
		text = append(text, value[string](asMap(line), "text"))
	}
	return strings.Join(text, " ")
}
