package disclosure

import (
	"maps"
	"math"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// offsets are a line's start and end in seconds from the card's start.
type offsets struct{ start, end float64 }

// lineOffsets is conversation_disclosure._interval's reading of a segment: two finite numbers.
func lineOffsets(line any) (offsets, bool) {
	fields, ok := line.(map[string]any)
	if !ok {
		return offsets{}, false
	}
	start, okA := number(fields["start"])
	end, okB := number(fields["end"])
	finite := func(f float64) bool { return !math.IsInf(f, 0) && !math.IsNaN(f) }
	return offsets{start, end}, okA && okB && finite(start) && finite(end)
}

// seconds is timedelta.total_seconds.
func seconds(from, to time.Time) float64 { return float64(to.Sub(from).Microseconds()) / 1e6 }

// reaches mirrors _reaching. A line may extend past either edge of the card.
// This check also applies to legacy cards that would otherwise keep their entire text.
func reaches(row readmodel.Row, card, removed window) bool {
	if card.overlaps(removed) {
		return true
	}
	left, right := seconds(card.start, removed.start), seconds(card.start, removed.end)
	for _, line := range as[[]any](row["transcript_segments"]) {
		if at, ok := lineOffsets(line); ok && min(at.start, at.end) < right && max(at.start, at.end) > left {
			return true
		}
	}
	return false
}

// vouched is transcript_fits_card and _claimed: every line has a real place inside the card and
// inside one owned window, allowing for float rounding of its offsets. STT can time a word at a
// single instant inside the card.
func vouched(segments any, card window, owned []window) bool {
	const rounding = 0.01
	lines, ok := segments.([]any)
	if !ok || len(lines) == 0 {
		return false
	}
	length := seconds(card.start, card.end)
	for _, line := range lines {
		at, ok := lineOffsets(line)
		instant := 0 < at.start && at.start == at.end && at.end < length
		if !ok || !instant && (at.start < 0 || at.start >= at.end || at.end > length) {
			return false
		}
		if !slices.ContainsFunc(owned, func(w window) bool {
			return seconds(card.start, w.start)-rounding <= at.start && at.end <= seconds(card.start, w.end)+rounding
		}) {
			return false
		}
	}
	return true
}

// noSpeech is recorded_no_speech: the untouched row of a Finish without speech, with no lines, that
// title and no other notes. Any other card with no lines has lost them, to a repeat of deleted speech
// or to a transcript that could not be read, and its notes may still retell them.
func noSpeech(row readmodel.Row) bool {
	lines, ok := row["transcript_segments"].([]any)
	notes := as[map[string]any](row["structured"])
	if !ok || len(lines) > 0 || notes["title"] != "No speech detected" || truthy(row["apps_results"]) {
		return false
	}
	for key, value := range notes {
		if key != "title" && key != "emoji" && key != "category" && truthy(value) {
			return false
		}
	}
	return true
}

// cut is project_intervals: the lines that lie inside an owned window and touch no deleted one.
// A line across a cut has no trustworthy word boundary, and the title, the summary and every
// other text about the whole card may retell what was deleted, so none of them is kept. Where the
// card is in the pipeline is: without it a client shows a recording that is still going as finished.
// With points a word at a single instant stays, too, if that lies inside an owned window and outside every cut.
func cut(row readmodel.Row, cuts, owned []window, points bool) (readmodel.Row, error) {
	switch row["started_at"].(type) {
	case time.Time, string:
	default:
		return nil, ErrHidden // _instant reads no epoch seconds
	}
	origin, _ := instant(row["started_at"])
	var kept []any
	for _, line := range as[[]any](row["transcript_segments"]) {
		at, ok := lineOffsets(line)
		point := points && 0 < at.start && at.start == at.end
		if !ok || !point && (at.start < 0 || at.start >= at.end) {
			continue
		}
		if slices.ContainsFunc(cuts, func(w window) bool {
			left, right := seconds(origin, w.start), seconds(origin, w.end)
			return at.start < right && at.end > left || point && (at.start == left || at.start == right)
		}) || !slices.ContainsFunc(owned, func(w window) bool {
			left, right := seconds(origin, w.start), seconds(origin, w.end)
			return w.start.Before(w.end) && left <= at.start && at.end <= right && !(point && (at.start == left || at.start == right))
		}) {
			continue
		}
		kept = append(kept, map[string]any(pick(as[map[string]any](line), "id", "start", "end", "text", "speaker", "is_user")))
	}
	if len(kept) == 0 {
		return nil, ErrHidden
	}
	card := pick(row, "id", "recording", "started_at", "created_at", "finished_at", "status", "visibility", "source",
		"discarded", "tile_state", "home_step", "v3_derived", "starred", "folder_id")
	card["transcript_segments"] = kept
	card["structured"] = map[string]any{"title": "", "overview": ""}
	return card, nil
}

// notes is what the card's notes say, without the tasks, events and claims that other readers act on.
func notes(row readmodel.Row) map[string]any {
	out := map[string]any{"title": "", "overview": ""}
	maps.Copy(out, pick(as[map[string]any](row["structured"]), "title", "overview", "sections", "emoji", "category"))
	return out
}

func pick(row map[string]any, keys ...string) readmodel.Row {
	out := readmodel.Row{}
	for _, key := range keys {
		if value, ok := row[key]; ok {
			out[key] = value
		}
	}
	return out
}
