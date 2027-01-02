package detailread

import (
	"maps"
	"regexp"
	"slices"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// PresentNoteSections is present_generated_note_sections (utils/conversations/render.py line
// 174 on origin/main 1dface029431): stored v3 notes lose UUID citation parentheticals, and the
// recovered ids join each section's source_segment_ids. The row is not changed; a changed row
// is a copy.
//
// Order: the last step of get_conversation_by_id (routers/conversations.py lines 1926-1928),
// after homeproject.DetailHold, whose historical projection reads the uncleaned sections.
func PresentNoteSections(conv readmodel.Row) readmodel.Row {
	if conv["v3_derived"] != true || conv["v3_notes_written"] != true {
		return conv
	}
	structured, ok := conv["structured"].(map[string]any)
	if !ok {
		return conv
	}
	sections, ok := structured["sections"].([]any)
	if !ok || len(sections) == 0 {
		return conv
	}
	ids := transcriptIDs(conv["transcript_segments"])
	projected := make([]any, len(sections))
	changed := false
	for i, section := range sections {
		projected[i] = section
		fields := asMap(section)
		body, isString := fields["body_markdown"].(string)
		if !isString {
			continue
		}
		clean, recovered := repairNoteCitations(body, ids)
		if clean == body {
			continue
		}
		changed = true
		projected[i] = repairedSection(fields, clean, recovered)
	}
	if !changed {
		return conv
	}
	next := make(map[string]any, len(structured))
	maps.Copy(next, structured)
	next["sections"] = projected
	if overview, ok := structured["overview"].(string); ok && pyStrip(overview) == renderSections(sections) {
		next["overview"] = renderSections(projected)
	}
	out := make(readmodel.Row, len(conv))
	maps.Copy(out, conv)
	out["structured"] = next
	return out
}

func transcriptIDs(segments any) map[string]bool {
	ids := map[string]bool{}
	for _, segment := range asList(segments) {
		if id, ok := field(segment, "id").(string); ok && id != "" {
			ids[id] = true
		}
	}
	return ids
}

func repairedSection(fields map[string]any, clean string, recovered []string) map[string]any {
	section := make(map[string]any, len(fields)+1)
	maps.Copy(section, fields)
	section["body_markdown"] = clean
	if len(recovered) == 0 {
		return section
	}
	sources := asList(fields["source_segment_ids"])
	merged := make([]any, 0, len(sources)+len(recovered))
	seen := map[any]bool{}
	add := func(v any) {
		if !hashable(v) {
			merged = append(merged, v)
			return
		}
		if !seen[v] {
			seen[v] = true
			merged = append(merged, v)
		}
	}
	for _, v := range sources {
		add(v)
	}
	for _, id := range recovered {
		add(id)
	}
	section["source_segment_ids"] = merged
	return section
}

func hashable(v any) bool {
	switch v.(type) {
	case []any, map[string]any, []byte:
		return false
	default:
		return true
	}
}

// renderSections is summary_selection.py render_sections_markdown.
func renderSections(sections []any) string {
	ordered := make([]any, 0, len(sections))
	var sideNotes []any
	for _, section := range sections {
		if field(section, "kind") == "side_notes" {
			sideNotes = append(sideNotes, section)
		} else {
			ordered = append(ordered, section)
		}
	}
	ordered = append(ordered, sideNotes...)
	rendered := make([]string, 0, len(ordered))
	for _, section := range ordered {
		heading, body := pyStrip(asString(field(section, "heading"))), pyStrip(asString(field(section, "body_markdown")))
		switch {
		case heading != "" && body != "":
			rendered = append(rendered, "## "+heading+"\n\n"+body)
		case body != "":
			rendered = append(rendered, body)
		}
	}
	return strings.Join(rendered, "\n\n")
}

// Citation repair: meeting_notes_validation.py repair_note_citations with
// uuid_parentheticals_only=True, the only mode a detail read uses. Python's patterns use
// lookarounds and backreferences, so each is a scanner here, named after its pattern.

const removalMarker = "\x00"

var (
	segmentUUIDSearch = regexp.MustCompile(`(?i)[0-9a-f]{8}-[0-9a-f]{4}-[45][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}`)
	segmentUUIDFull   = regexp.MustCompile(`(?i)\A[0-9a-f]{8}-[0-9a-f]{4}-[45][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\z`)
)

// repairNoteCitations sweeps to a fixed point, as Python does.
func repairNoteCitations(text string, valid map[string]bool) (string, []string) {
	var recovered []string
	for {
		cleaned, ids := repairPass(text, valid)
		recovered = append(recovered, ids...)
		if cleaned == text {
			return cleaned, dedupe(recovered)
		}
		text = cleaned
	}
}

// repairPass is _repair_note_citation_pass(uuid_parentheticals_only=True).
func repairPass(text string, valid map[string]bool) (string, []string) {
	if !segmentUUIDSearch.MatchString(text) {
		return text, nil
	}
	prefix := ""
	for strings.Contains(text, prefix) {
		prefix += ""
	}
	var keys, values []string
	text = protectCode(text, func(value string) string {
		key := prefix + strings.Repeat("", len(keys)) + ""
		keys, values = append(keys, key), append(values, value)
		return key
	})
	var recovered []string
	text = citationUnits(text, func(value string) string {
		tokens := splitTokens(value[1 : len(value)-1])
		if len(tokens) == 0 {
			return value
		}
		for _, token := range tokens {
			if !segmentUUIDFull.MatchString(token) {
				return value
			}
		}
		for _, token := range tokens {
			if valid[token] {
				recovered = append(recovered, token)
			}
		}
		return removalMarker
	})
	text = cleanParentheticalRemovals(text)
	if strings.Contains(text, removalMarker) {
		text = cleanAfterRemoval(text)
	}
	if strings.Contains(text, "\x01") {
		text = pyStrip(strings.ReplaceAll(text, "\x01", ""))
	}
	for i, key := range slices.Backward(keys) {
		text = strings.ReplaceAll(text, key, values[i])
	}
	return text, dedupe(recovered)
}

func dedupe(values []string) []string {
	seen := map[string]bool{}
	out := make([]string, 0, len(values))
	for _, v := range values {
		if !seen[v] {
			seen[v] = true
			out = append(out, v)
		}
	}
	return out
}

// splitTokens is `[t for t in re.split(r'[\s,;]+', s) if t]`.
func splitTokens(s string) []string {
	return strings.FieldsFunc(s, func(r rune) bool { return pySpace(r) || r == ',' || r == ';' })
}

// protectCode replaces every _CODE_RE match (a fenced block, else an inline code span).
func protectCode(s string, protect func(string) string) string {
	var b strings.Builder
	for i := 0; i < len(s); {
		end := fencedCode(s, i)
		if end < 0 {
			end = inlineCode(s, i)
		}
		if end >= 0 {
			b.WriteString(protect(s[i:end]))
			i = end
			continue
		}
		_, size := utf8.DecodeRuneInString(s[i:])
		b.WriteString(s[i : i+size])
		i += size
	}
	return b.String()
}

func isBlank(c byte) bool { return c == ' ' || c == '\t' }

// fencedCode is `(?m)^[ \t]{0,3}(?P<fence>`{3,}|~{3,})[^\n]*\n[\s\S]*?(?:^[ \t]{0,3}(?P=fence)[`~]*[ \t]*(?:\n|$)|\Z)`.
func fencedCode(s string, i int) int {
	if i > 0 && s[i-1] != '\n' {
		return -1
	}
	j := i
	for n := 0; n < 3 && j < len(s) && isBlank(s[j]); n++ {
		j++
	}
	if j >= len(s) || s[j] != '`' && s[j] != '~' {
		return -1
	}
	k := j
	for k < len(s) && s[k] == s[j] {
		k++
	}
	newline := strings.IndexByte(s[k:], '\n')
	if k-j < 3 || newline < 0 {
		return -1
	}
	fence := s[j:k]
	for p := k + newline + 1; p < len(s); p++ {
		if s[p-1] == '\n' {
			if end := closingFence(s, p, fence); end >= 0 {
				return end
			}
		}
	}
	return len(s)
}

func closingFence(s string, p int, fence string) int {
	j := p
	for n := 0; n < 3 && j < len(s) && isBlank(s[j]); n++ {
		j++
	}
	if !strings.HasPrefix(s[j:], fence) {
		return -1
	}
	j += len(fence)
	for j < len(s) && (s[j] == '`' || s[j] == '~') {
		j++
	}
	for j < len(s) && isBlank(s[j]) {
		j++
	}
	switch {
	case j == len(s):
		return j
	case s[j] == '\n':
		return j + 1
	default:
		return -1
	}
}

// inlineCode is "(?P<ticks>`+)(?!`)[\s\S]*?(?<!`)(?P=ticks)(?!`)". A failed run start is retried
// one tick later by the caller's scan, as the regex engine does.
func inlineCode(s string, i int) int {
	if s[i] != '`' {
		return -1
	}
	k := i
	for k < len(s) && s[k] == '`' {
		k++
	}
	ticks := s[i:k]
	for q := k; q+len(ticks) <= len(s); q++ {
		if s[q-1] != '`' && s[q:q+len(ticks)] == ticks && (q+len(ticks) == len(s) || s[q+len(ticks)] != '`') {
			return q + len(ticks)
		}
	}
	return -1
}

// citationUnits is _CITATION_UNIT_RE.sub: a Markdown link, else a parenthetical not after `]`,
// else a bracket unit. Links and brackets pass through unchanged in this mode, but they consume
// their text, so a parenthetical inside one is never a unit.
func citationUnits(s string, paren func(string) string) string {
	var b strings.Builder
	for i := 0; i < len(s); {
		r, size := utf8.DecodeRuneInString(s[i:])
		end := -1
		switch r {
		case '[':
			if end = markdownLink(s, i); end < 0 {
				end = bracketUnit(s, i+size)
			}
		case '［', '【':
			end = bracketUnit(s, i+size)
		case '(':
			if i == 0 || s[i-1] != ']' {
				if end = parenthetical(s, i); end >= 0 {
					b.WriteString(paren(s[i:end]))
					i = end
					continue
				}
			}
		}
		if end < 0 {
			end = i + size
		}
		b.WriteString(s[i:end])
		i = end
	}
	return b.String()
}

// markdownLink is `\[[^\[\]\n]*\]\([^\n)]*\)`.
func markdownLink(s string, i int) int {
	j := i + 1
	for j < len(s) && s[j] != '[' && s[j] != ']' && s[j] != '\n' {
		j++
	}
	if j+1 >= len(s) || s[j] != ']' || s[j+1] != '(' {
		return -1
	}
	j += 2
	for j < len(s) && s[j] != '\n' && s[j] != ')' {
		j++
	}
	if j >= len(s) || s[j] != ')' {
		return -1
	}
	return j + 1
}

// bracketUnit is the rest of `[\[［【][^\[\]［］【】\n]*[\]］】]` after its opener.
func bracketUnit(s string, j int) int {
	for j < len(s) {
		r, size := utf8.DecodeRuneInString(s[j:])
		switch r {
		case ']', '］', '】':
			return j + size
		case '[', '［', '【', '\n':
			return -1
		}
		j += size
	}
	return -1
}

// parenthetical is `\(((?:[^()\n]|\([^()\n]*\))+)\)`.
func parenthetical(s string, i int) int {
	items := 0
	for j := i + 1; j < len(s); {
		switch s[j] {
		case ')':
			if items == 0 {
				return -1
			}
			return j + 1
		case '\n':
			return -1
		case '(':
			k := j + 1
			for k < len(s) && s[k] != '(' && s[k] != ')' && s[k] != '\n' {
				k++
			}
			if k >= len(s) || s[k] != ')' {
				return -1
			}
			j = k + 1
		default:
			j++
		}
		items++
	}
	return -1
}

const sharedUUID = `[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}`

var sharedReferences = regexp.MustCompile(`(?i)[ \t]?\((` + sharedUUID + `(?:[ \t,;]+` + sharedUUID + `)*)\)`)

// PresentSharedNote also removes citations made entirely of this transcript's
// IDs from the editable overview. Leave Markdown link targets untouched.
func PresentSharedNote(row readmodel.Row) readmodel.Row {
	row = PresentNoteSections(row)
	note := asMap(row["structured"])
	overview, ok := note["overview"].(string)
	if !ok || !sharedReferences.MatchString(overview) {
		return row
	}
	ids := transcriptIDs(row["transcript_segments"])
	var clean strings.Builder
	last := 0
	for _, loc := range sharedReferences.FindAllStringSubmatchIndex(overview, -1) {
		if loc[0] > 0 && overview[loc[0]-1] == ']' {
			if overview[loc[0]] == '(' {
				continue
			}
			// Retry at the opening parenthesis after a space, as Python's lookbehind does.
			loc[0]++
		}
		tokens := splitTokens(overview[loc[2]:loc[3]])
		if !slices.ContainsFunc(tokens, func(id string) bool { return !ids[id] }) {
			clean.WriteString(overview[last:loc[0]])
			last = loc[1]
		}
	}
	clean.WriteString(overview[last:])
	row = maps.Clone(row)
	note = maps.Clone(note)
	note["overview"] = clean.String()
	row["structured"] = note
	return row
}
