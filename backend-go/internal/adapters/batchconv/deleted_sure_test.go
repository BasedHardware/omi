package batchconv

import (
	"maps"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
)

// Words of an owner who also refuses cloud storage are erased at once only when all of the hidden ones lie in time that
// the owner surely deleted. The clock margin, a deletion of unknown reach and one that covers other people's time are
// not sure.
func TestWhichHiddenWordsWereSurelyDeleted(t *testing.T) {
	mark := func(id string, from, until int64, more map[string]any) timedMark {
		fields := map[string]any{"client_session_id": nil, "client_device_id": "ios", "started_at": time.Unix(from, 0),
			"finished_at": time.Unix(until, 0), "deleted_at": time.Unix(9000, 0)}
		maps.Copy(fields, more)
		return timed(fields, id)
	}
	one, two := mark("one", 1000, 1100, nil), mark("two", 1100, 1200, nil)
	for name, tc := range map[string]struct {
		marks []timedMark
		words [][2]float64
		gone  int
		sure  bool
	}{
		"inside":                          {[]timedMark{one}, [][2]float64{{1010, 1011}, {1090, 1091}}, 2, true},
		"some words go on after it":       {[]timedMark{one}, [][2]float64{{1010, 1011}, {1150, 1151}}, 1, true},
		"one word in the clock margin":    {[]timedMark{one}, [][2]float64{{1010, 1011}, {1101, 1102}}, 2, false},
		"in two deletions side by side":   {[]timedMark{one, two}, [][2]float64{{1090, 1091}, {1110, 1111}}, 2, true},
		"in the margin of one, in one":    {[]timedMark{one, two}, [][2]float64{{1101, 1102}}, 1, true},
		"the deletion has merged sources": {[]timedMark{mark("one", 1000, 1100, map[string]any{"has_merged_sources": true})}, [][2]float64{{1010, 1011}}, 1, false},
		"under a legal hold":              {[]timedMark{mark("one", 1000, 1100, map[string]any{"legal_hold_deferred": true})}, [][2]float64{{1010, 1011}}, 1, false},
		"no end is known":                 {[]timedMark{mark("one", 1000, 1100, map[string]any{"finished_at": nil})}, [][2]float64{{1010, 1011}}, 1, false},
		"also in one whose end is known":  {[]timedMark{one, mark("open", 1005, 1100, map[string]any{"finished_at": nil})}, [][2]float64{{1010, 1011}}, 1, true},
	} {
		t.Run(name, func(t *testing.T) {
			media := rules.AssignmentMedia{CaptureAt: 1000}
			for _, word := range tc.words {
				media.Words = append(media.Words, rules.AssignmentWord{Text: "word", Start: word[0] - 1000, End: word[1] - 1000})
			}
			gone, _, sure := (SessionWriter{}).deletedIn(&deletedReader{marks: tc.marks}, media, "ios")
			if count(gone) != tc.gone || sure != tc.sure {
				t.Fatalf("%d hidden, sure %t; want %d, %t", count(gone), sure, tc.gone, tc.sure)
			}
		})
	}
}
