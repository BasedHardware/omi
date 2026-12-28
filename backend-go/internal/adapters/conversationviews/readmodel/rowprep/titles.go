package rowprep

import (
	"fmt"
	"maps"
	"strings"
	"time"
	_ "time/tzdata" // the distroless apid image has no zoneinfo; Python reads its own tzdata
	"unicode"
)

// Neutral Home titles: utils/conversations/home_titles.neutralize_minimum_title, with its kill
// switch HOME_NEUTRAL_MINIMUM_TITLES at its default (on). A transcript-echo title that is not
// the row's real title yet reads as "Recording · 3:14 PM" in the owner's time zone.

const titleMaxChars = 60

// project_home withholds legacy End notes before deferring titles or applying corrections.
func maskEndNotes(row map[string]any) {
	if !equal(row["status"], "completed") || !truthy(row["v3_end_record"]) {
		return
	}
	for _, item := range asList(row[fieldSegments]) {
		if strings.IndexFunc(pyStr(textOr(asMap(item))), contentUnit) >= 0 {
			return
		}
	}
	row["status"], row["tile_state"], row["home_step"] = "processing", "transcribing", "transcribing"
	row["structured"] = map[string]any{"title": asString(row["user_title"]), "overview": ""}
	row["summary_output_present"], row["summary_covers_through"], row["v3_notes_written"] = false, nil, false
}

// summary_quality.content_units counts the two explicit ranges and Unicode
// alphanumerics. Only the presence of a first match matters here.
func contentUnit(r rune) bool {
	return (r >= 0x3040 && r <= 0x30ff) || (r >= 0x3400 && r <= 0x9fff) || unicode.IsLetter(r) || unicode.IsNumber(r)
}

// neutralizeTitle returns the row, or a copy with the neutral title. The owner's time zone is
// read only when a title is replaced.
func neutralizeTitle(row map[string]any, timeZone func() (*string, error)) (map[string]any, error) {
	if equal(row["finalization_status"], "dead_letter") || truthy(row["summary_retryable"]) ||
		truthy(row["own_key_refusal"]) || (truthy(row["user_title"]) && strip(pyStr(row["user_title"])) != "") {
		return row, nil
	}
	structured, err := mapping(row["structured"])
	if err != nil {
		return nil, err
	}
	minimum, err := minimumTitle(row, structured)
	if err != nil {
		return nil, err
	}
	lazy, err := deferredPreviewTitle(row)
	if err != nil {
		return nil, err
	}
	if !minimum && !lazy {
		return row, nil
	}
	started := row["started_at"]
	if !truthy(started) {
		started = row["created_at"]
	}
	zone, err := zoneName(timeZone)
	if err != nil {
		return nil, err
	}
	title, err := fallbackTitle(started, zone)
	if err != nil {
		return nil, err
	}
	provenance := "server_minimum"
	if equal(structured["title_provenance"], "historical_minimum") {
		provenance = "historical_minimum"
	}
	neutral := maps.Clone(structured)
	neutral["title"], neutral["title_provenance"] = title, provenance
	result := maps.Clone(row)
	result["structured"] = neutral
	return result, nil
}

// minimumTitle is the `minimum` test: a short, below-floor or summary-owed row whose title is a
// stand-in, or the transcript's own first sentence.
func minimumTitle(row, structured map[string]any) (bool, error) {
	provenance := structured["title_provenance"]
	text, err := transcriptText(row[fieldSegments])
	if err != nil {
		return false, err
	}
	start, isStart := row["started_at"].(time.Time)
	end, isEnd := row["finished_at"].(time.Time)
	short := false
	if isStart && isEnd {
		seconds := micros(end).Sub(micros(start)).Seconds()
		short = seconds >= 0 && seconds <= 60
	}
	floor := equal(row["summary_blocked_reason"], "content_below_floor")
	if !floor {
		decision, err := mapping(row["relevance_decision"])
		if err != nil {
			return false, err
		}
		floor = equal(decision["reason"], "content_below_floor")
	}
	if !short && !floor && !summaryOwed(row) {
		return false, nil
	}
	if !hashable(provenance) {
		return false, fmt.Errorf("rowprep: unhashable title_provenance: %w", errPython)
	}
	if equal(provenance, "server_minimum") || equal(provenance, "historical_minimum") {
		return true, nil
	}
	return !truthy(provenance) && text != "" &&
		equal(structured["title"], truncateOnWordBoundary(firstSentence(text))), nil
}

// transcriptText joins every dict segment's stripped str(text) with single spaces.
func transcriptText(segments any) (string, error) {
	items, err := orEmpty(segments)
	if err != nil {
		return "", err
	}
	var parts []string
	for _, item := range items {
		if segment, ok := item.(map[string]any); ok {
			if part := segmentText(segment); part != "" {
				parts = append(parts, part)
			}
		}
	}
	return strings.Join(parts, " "), nil
}

// segmentText is str(segment.get('text') or ”).strip().
func segmentText(segment map[string]any) string {
	if !truthy(segment["text"]) {
		return ""
	}
	return strip(pyStr(segment["text"]))
}

// summaryOwed is home_titles.summary_owed.
func summaryOwed(row map[string]any) bool {
	return row["summary_due_at"] != nil && !truthy(row["summary_completed_at"]) && !truthy(row["summary_output_present"])
}

// deferredPreviewTitle is is_deferred_preview_title: an unmarked title that is exactly the first
// eight words of the first spoken segment, on a row with no notes.
func deferredPreviewTitle(row map[string]any) (bool, error) {
	items, err := orEmpty(row[fieldSegments])
	if err != nil {
		return false, err
	}
	first := ""
	for _, item := range items {
		if segment, ok := item.(map[string]any); ok {
			if first = segmentText(segment); first != "" {
				break
			}
		}
	}
	structured, ok := row["structured"].(map[string]any)
	if !ok {
		return false, nil // a non-map structured has no title equal to a string
	}
	if truthy(structured["title_provenance"]) {
		return false, nil
	}
	if noted, err := notesPresent(structured); noted || err != nil {
		return false, err
	}
	words := fields(first)
	return len(words) >= 8 && equal(structured["title"], strings.Join(words[:8], " ")), nil
}

// notesPresent is summary_delivery.present: an overview or a section body with text.
func notesPresent(structured map[string]any) (bool, error) {
	if overview, ok := structured["overview"].(string); ok && strip(overview) != "" {
		return true, nil
	}
	sections, present := structured["sections"]
	if !present {
		sections = []any{}
	}
	items, err := orEmpty(sections)
	if err != nil {
		return false, err
	}
	for _, item := range items {
		if section, ok := item.(map[string]any); ok {
			if body, ok := section["body_markdown"].(string); ok && strip(body) != "" {
				return true, nil
			}
		}
	}
	return false, nil
}

// firstSentence is deterministic_minimum.first_sentence.
func firstSentence(text string) string {
	collapsed := strings.Join(fields(text), " ")
	if i := strings.IndexAny(collapsed, ".!?"); i >= 0 {
		return collapsed[:i+1]
	}
	return collapsed
}

// truncateOnWordBoundary is deterministic_minimum.truncate_on_word_boundary at 60 characters.
func truncateOnWordBoundary(text string) string {
	if runes(text) <= titleMaxChars {
		return text
	}
	head := prefix(text, titleMaxChars)
	boundary := strings.LastIndex(head, " ")
	if boundary <= 0 {
		return head
	}
	return strings.TrimRightFunc(head[:boundary], isSpace)
}

// zoneName is home_titles._zone: a failed zone read renders in UTC; only a spent read budget
// fails the row. No zone is "", which fallback_title also reads as none.
func zoneName(timeZone func() (*string, error)) (string, error) {
	if timeZone == nil {
		return "", nil
	}
	zone, err := timeZone()
	if isBudget(err) {
		return "", fmt.Errorf("rowprep: time zone: %w", err)
	}
	if err == nil && zone != nil {
		return *zone, nil
	}
	return "", nil // any other zone read failure renders in UTC
}

// fallbackTitle is deterministic_minimum.fallback_title: "Recording · 3:14 PM" in the zone, or
// in UTC when the zone is absent or unknown; "Recording" with no time.
func fallbackTitle(started any, zone string) (string, error) {
	const label = "Recording"
	if started == nil {
		return label, nil
	}
	moment, ok := started.(time.Time)
	if !ok {
		return "", fmt.Errorf("rowprep: title time is a %T: %w", started, errPython)
	}
	moment = moment.UTC()
	if zone != "" && zone != "Local" {
		if loc, err := time.LoadLocation(zone); err == nil {
			moment = moment.In(loc)
		}
	}
	return label + " · " + strings.TrimLeft(moment.Format("03:04 PM"), "0"), nil
}
