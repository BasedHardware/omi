package rowprep

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"maps"
	"strings"
	"unicode"

	"github.com/google/uuid"
)

// Transcript corrections: utils/agent_capabilities/transcripts.project. Stored speech never
// changes; the read applies the owner's correction overlay to a copy, keeps the speech as
// original_text, and keeps only translations still bound to the projected text. Any failure
// other than a spent read budget serves the original speech instead.

// projectCorrections is project(uid, row).
func projectCorrections(row map[string]any, overlay func(string, any) ([]any, error),
	reveal func(any, bool) (any, error),
) error {
	if _, present := row[fieldSegments]; !present || !truthy(row["has_transcript_corrections"]) {
		return nil
	}
	err := applyOverlay(row, overlay, reveal)
	if err == nil {
		return nil
	}
	if isBudget(err) || unprovable(err) {
		return err
	}
	original, err := originals(row[fieldSegments])
	if err != nil {
		return err // Python's fallback itself raises on a segment it cannot restore
	}
	row[fieldSegments] = original
	return nil
}

func applyOverlay(row map[string]any, overlay func(string, any) ([]any, error),
	reveal func(any, bool) (any, error),
) error {
	if overlay == nil {
		return fmt.Errorf("rowprep: no overlay reader: %w", errPython)
	}
	id := asString(row["id"])
	entries, err := overlay(id, row["transcript_correction_overlay"])
	if err != nil {
		return err
	}
	projected, err := applyEntries(row[fieldSegments], entries)
	if err != nil {
		return err
	}
	row[fieldSegments] = projected
	segments := asList(projected) // a non-list here is empty: applyEntries refused the rest
	return filterTranslations(row, segments, reveal)
}

// segmentMaps is `for segment in segments` where each item must be a dict.
func segmentMaps(v any) ([]map[string]any, error) {
	items, err := iterate(v)
	if err != nil {
		return nil, err
	}
	out := make([]map[string]any, len(items))
	for i, item := range items {
		segment, ok := item.(map[string]any)
		if !ok {
			return nil, fmt.Errorf("rowprep: a %T segment: %w", item, errPython)
		}
		out[i] = segment
	}
	return out, nil
}

// applyEntries is apply_entries: project every live correction onto a copy of the speech.
func applyEntries(stored any, entries []any) (any, error) {
	copied := deepCopy(stored)
	segments, err := segmentMaps(copied)
	if err != nil {
		return nil, err
	}
	for _, segment := range segments {
		if _, present := segment["original_text"]; !present {
			segment["original_text"] = textOr(segment)
		}
	}
	places := linePlaces(segments)
	for _, item := range entries {
		correction, ok := item.(map[string]any)
		if !ok {
			return nil, fmt.Errorf("rowprep: a %T correction: %w", item, errPython)
		}
		if err := applyEntry(segments, places, correction); err != nil {
			return nil, err
		}
	}
	return copied, nil
}

// textOr is segment.get('text', ”).
func textOr(segment map[string]any) any {
	if text, present := segment["text"]; present {
		return text
	}
	return ""
}

// required is correction[key]: a missing key raises KeyError.
func required(correction map[string]any, key string) (any, error) {
	v, present := correction[key]
	if !present {
		return nil, fmt.Errorf("rowprep: correction has no %s: %w", key, errPython)
	}
	return v, nil
}

func applyEntry(segments []map[string]any, places map[string]int, correction map[string]any) error {
	undone, err := required(correction, "undone")
	if err != nil || truthy(undone) {
		return err
	}
	index, err := required(correction, "segment_index")
	if err != nil {
		return err
	}
	sid, found := correction["segment_id"].(string)
	if found {
		var place int
		if place, found = places[sid]; found {
			index = int64(place)
		}
	}
	segment, err := anchoredSegment(segments, correction, index, found)
	if err != nil {
		return err
	}
	kind, err := required(correction, "kind")
	if err != nil {
		return err
	}
	before, err := required(correction, "before")
	if err != nil {
		return err
	}
	after, err := required(correction, "after")
	if err != nil {
		return err
	}
	if equal(kind, "transcript") {
		if !equal(textOr(segment), before) {
			return fmt.Errorf("rowprep: transcript correction input changed: %w", errPython)
		}
		segment["text"] = after
		return nil
	}
	text, isText := textOr(segment).(string)
	term, isTerm := before.(string)
	if !isText || !isTerm {
		return fmt.Errorf("rowprep: term correction over non-text: %w", errPython)
	}
	replacement, isReplacement := after.(string)
	replaced, matched := replaceTerm(text, term, replacement)
	if matched && !isReplacement {
		return fmt.Errorf("rowprep: term replacement is a %T: %w", after, errPython)
	}
	segment["text"] = replaced
	return nil
}

// linePlaces is line_places: line id to index, for ids that only one line has.
func linePlaces(segments []map[string]any) map[string]int {
	places := map[string]int{}
	shared := map[string]bool{}
	for i, segment := range segments {
		for _, key := range []string{"id", "segment_id"} {
			id, isText := segment[key].(string)
			if !isText || id == "" || (key == "segment_id" && segment["id"] == id) {
				continue
			}
			if _, taken := places[id]; taken {
				shared[id] = true
			}
			places[id] = i
		}
	}
	for id := range shared {
		delete(places, id)
	}
	return places
}

// anchoredSegment finds the segment a correction names and checks its anchors: the index, the
// segment id and, unless that id alone names the line, the start.
func anchoredSegment(segments []map[string]any, correction map[string]any, index any, byID bool) (map[string]any, error) {
	beyond, err := compare(index, int64(len(segments)))
	if err != nil || beyond.ge() {
		return nil, fmt.Errorf("rowprep: transcript correction anchor unavailable: %w", errPython)
	}
	i, ok := intOrBool(index)
	if !ok || i < 0 {
		return nil, fmt.Errorf("rowprep: transcript correction index %v: %w", index, errPython)
	}
	segment := segments[i]
	anchors := []any{segment["id"], segment["segment_id"]}
	if !hashable(anchors[0]) || !hashable(anchors[1]) {
		return nil, fmt.Errorf("rowprep: unhashable segment anchor: %w", errPython)
	}
	if truthy(correction["legacy_anchor"]) && !truthy(segment["id"]) && !truthy(segment["segment_id"]) {
		conversation, missing := required(correction, "conversation_id")
		if missing != nil {
			return nil, missing
		}
		anchors = append(anchors, LegacySegmentID(conversation, index))
	}
	sid, err := required(correction, "segment_id")
	if err != nil {
		return nil, err
	}
	if truthy(sid) && !hashable(sid) {
		return nil, fmt.Errorf("rowprep: unhashable correction anchor: %w", errPython)
	}
	if truthy(sid) && !containsEqual(anchors, sid) {
		return nil, fmt.Errorf("rowprep: transcript correction anchor changed: %w", errPython)
	}
	if byID {
		return segment, nil
	}
	start, err := required(correction, "start")
	if err != nil {
		return nil, err
	}
	if !equal(segment["start"], start) {
		return nil, fmt.Errorf("rowprep: transcript correction anchor changed: %w", errPython)
	}
	return segment, nil
}

func containsEqual(values []any, v any) bool {
	for _, candidate := range values {
		if equal(candidate, v) {
			return true
		}
	}
	return false
}

// LegacySegmentID is models.transcript_segment.legacy_conversation_segment_id:
// uuid5(NAMESPACE_URL, 'omi/conversations/{id}/transcript-segments/{index}').
func LegacySegmentID(conversation, index any) string {
	name := "omi/conversations/" + pyStr(conversation) + "/transcript-segments/" + pyStr(index)
	return uuid.NewSHA1(uuid.NameSpaceURL, []byte(name)).String()
}

// replaceTerm is text_edits.replace_term: re.sub(r'(?<!\w)' + re.escape(before) + r'(?!\w)').
// \w is Python's Unicode word character: a letter, a number or the underscore. It also says
// whether anything matched, because only then does Python call the replacement.
func replaceTerm(text, before, after string) (string, bool) {
	chars := []rune(text)
	term := []rune(before)
	word := func(i int) bool {
		return i >= 0 && i < len(chars) && (unicode.IsLetter(chars[i]) || unicode.IsNumber(chars[i]) || chars[i] == '_')
	}
	matches := func(i int) bool {
		if i+len(term) > len(chars) || word(i-1) || word(i+len(term)) {
			return false
		}
		return string(chars[i:i+len(term)]) == before
	}
	var b strings.Builder
	matched := false
	for i := 0; i <= len(chars); {
		if matches(i) {
			matched = true
			b.WriteString(after)
			if len(term) > 0 {
				i += len(term)
				continue
			}
		}
		if i < len(chars) {
			b.WriteRune(chars[i])
		}
		i++
	}
	return b.String(), matched
}

// originals is transcripts.originals: speech restored from original_text.
func originals(v any) (any, error) {
	copied := deepCopy(v)
	segments, err := segmentMaps(copied)
	if err != nil {
		return nil, err
	}
	for _, segment := range segments {
		if original, present := segment["original_text"]; present {
			delete(segment, "original_text")
			if original != nil {
				segment["text"] = original
			}
		}
	}
	return copied, nil
}

// filterTranslations is filter_projected_translations: a translation stays only while the
// materialization record binds it to this segment's projected text, or when no record exists
// for its language and the segment is uncorrected.
func filterTranslations(row map[string]any, segments []any, reveal func(any, bool) (any, error)) error {
	metadata := map[string]any{}
	if raw := row["translation_materializations"]; raw != nil {
		v, err := reveal(raw, true)
		if unprovable(err) {
			return fmt.Errorf("rowprep: translation materializations: %w", err)
		}
		if m, ok := v.(map[string]any); ok && err == nil {
			metadata = m
		}
	}
	for index, item := range segments {
		segment := asMap(item) // applyEntries made every item a map
		if _, present := segment["translations"]; !present {
			continue
		}
		targets, err := segmentTargets(row, segment, index, metadata)
		if err != nil {
			return err
		}
		kept, err := keptTranslations(segment, targets)
		if err != nil {
			return err
		}
		segment["translations"] = kept
	}
	return nil
}

func segmentTargets(row, segment map[string]any, index int, metadata map[string]any) (map[string]any, error) {
	key := segment["id"]
	if !truthy(key) {
		conversation, present := row["id"]
		if !present {
			return nil, fmt.Errorf("rowprep: row has no id: %w", errPython)
		}
		key = LegacySegmentID(conversation, int64(index))
	}
	if !hashable(key) {
		return nil, fmt.Errorf("rowprep: unhashable segment id: %w", errPython)
	}
	s := asString(key)
	targets, ok := metadata[s].(map[string]any)
	if _, isString := key.(string); !isString || !ok {
		targets = map[string]any{}
	}
	return targets, nil
}

func keptTranslations(segment, targets map[string]any) ([]any, error) {
	text, ok := textOr(segment).(string)
	if !ok {
		return nil, fmt.Errorf("rowprep: segment text is a %T: %w", textOr(segment), errPython)
	}
	source := sha256Hex(text)
	items, err := orEmpty(segment["translations"])
	if err != nil {
		return nil, err
	}
	kept := []any{}
	for _, item := range items {
		translation, ok := item.(map[string]any)
		if !ok {
			return nil, fmt.Errorf("rowprep: a %T translation: %w", item, errPython)
		}
		keep, err := boundTranslation(segment, translation, targets, source)
		if err != nil {
			return nil, err
		}
		if keep {
			kept = append(kept, translation)
		}
	}
	return kept, nil
}

func boundTranslation(segment, translation, targets map[string]any, source string) (bool, error) {
	lang := translation["lang"]
	if !hashable(lang) {
		return false, fmt.Errorf("rowprep: unhashable translation lang: %w", errPython)
	}
	name, isName := lang.(string)
	target, isTarget := targets[name].(map[string]any)
	if isName && isTarget && equal(target["source"], source) {
		text, ok := textOr(translation).(string)
		if !ok {
			return false, fmt.Errorf("rowprep: translation text is a %T: %w", textOr(translation), errPython)
		}
		if equal(target["translation"], sha256Hex(text)) {
			return true, nil
		}
	}
	if _, known := targets[name]; isName && known {
		return false, nil
	}
	text, hasText := segment["text"]
	original, hasOriginal := segment["original_text"]
	if !hasText || !hasOriginal {
		return false, fmt.Errorf("rowprep: segment text missing: %w", errPython)
	}
	return equal(text, original), nil
}

func sha256Hex(s string) string {
	sum := sha256.Sum256([]byte(s))
	return hex.EncodeToString(sum[:])
}

// CorrectSegments applies a verified owner overlay to a copy of the stored
// transcript. A malformed overlay cannot be treated as an empty one by MCP.
func CorrectSegments(segments, entries []any) ([]any, error) {
	projected, err := applyEntries(segments, entries)
	if err != nil {
		return nil, err
	}
	return asList(projected), nil
}

// RetainedAnchors resolves corrections against the original capture, never the
// renumbered projection. A previous edit may already have changed the quoted word. When lines may have
// moved, a correction that only its place names must also quote the line: another line can be there now.
func RetainedAnchors(original []any, kept any) func([]map[string]any, bool) bool {
	lines, err := segmentMaps(original)
	if err != nil {
		return nil
	}
	places := linePlaces(lines)
	type key struct {
		start, end float64
		text       string
	}
	identify := func(line map[string]any) (key, bool) {
		start, a := realNumber(line["start"])
		end, b := realNumber(line["end"])
		text, c := line["text"].(string)
		return key{start, end, text}, a && b && c && text != ""
	}
	retained := map[key]bool{}
	for _, v := range asList(kept) {
		line := asMap(v)
		if k, ok := identify(line); ok {
			retained[k] = true
		}
	}
	return func(entries []map[string]any, moved bool) bool {
		for _, entry := range entries {
			line, named := reviewLine(lines, places, entry)
			k, ok := identify(line)
			if !ok || !retained[k] || moved && !named && !quotes(k.text, entry["before"]) {
				return false
			}
		}
		return len(entries) > 0
	}
}

// quotes reports whether a line still says what a correction replaced. A speaker's name never does.
func quotes(line string, before any) bool {
	quoted, ok := before.(string)
	if !ok || strings.TrimSpace(quoted) == "" {
		return false
	}
	_, found := replaceTerm(line, quoted, quoted)
	return found
}

// reviewLine finds the line of a correction, and whether an ID of its own names it.
func reviewLine(lines []map[string]any, places map[string]int, entry map[string]any) (map[string]any, bool) {
	sid, ok := entry["segment_id"].(string)
	if !ok && entry["segment_id"] != nil {
		return nil, false
	}
	index, unique := places[sid]
	if !unique {
		i, valid := integer(pythonNumbers(entry["segment_index"]))
		start, dated := realNumber(pythonNumbers(entry["start"]))
		if !valid || !dated || i < 0 || i >= int64(len(lines)) {
			return nil, false
		}
		index = int(i)
		entry = maps.Clone(entry)
		entry["start"], entry["segment_id"] = start, sid
	}
	line, err := anchoredSegment(lines, entry, int64(index), unique)
	if err != nil {
		return nil, false
	}
	return line, unique
}
