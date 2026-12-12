package reviewstore

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"strings"
	"unicode"
	"unicode/utf8"

	"golang.org/x/text/cases"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
)

const (
	diffContext = 120
	diffSpan    = 240
	diffText    = 500
	diffLabel   = 180
)

type excerpt struct {
	field, before, after, left, right, label string
	occurrences                              int
}

func extractChangeDiff(row, change map[string]any) *review.ChangeDiff {
	if mergeChange(row, change) {
		if diff := finishDiff(change, mergeExcerpt(row, change)); diff != nil {
			return diff
		}
	}
	for _, extract := range []func(map[string]any, map[string]any) excerpt{transcriptExcerpt, memoryExcerpt, editExcerpt} {
		if diff := finishDiff(change, extract(row, change)); diff != nil {
			return diff
		}
	}
	return nil
}

func mergeChange(row, change map[string]any) bool {
	kind := change["edit_kind"]
	if !truthy(kind) {
		kind = change["kind"]
	}
	return strings.HasPrefix(text(kind), "merge") || truthy(row["memory_merge"]) || truthy(row["entity_merge"])
}

func mergeExcerpt(row, change map[string]any) excerpt {
	labels := refLabels(change)
	if len(labels) < 2 {
		labels = contentLabels(row["before"])
	}
	before := text(change["before"])
	if len(labels) < 2 && strings.Contains(before, " + ") {
		labels = trimmedLabels(strings.Split(before, " + "))
	}
	if len(labels) < 2 {
		return excerpt{}
	}
	after := text(change["after"])
	if after == "" {
		after = text(asObject(row["memory_edit"])["content"])
	}
	if after == "" {
		after = labels[0]
	}
	visible := make([]string, 0, min(8, len(labels)))
	for _, label := range labels[:min(8, len(labels))] {
		visible = append(visible, flat(label, diffLabel))
	}
	return excerpt{field: "merge", before: strings.Join(visible, " + "), after: after, label: labels[0], occurrences: len(labels)}
}

func trimmedLabels(values []string) []string {
	var labels []string
	for _, value := range values {
		if label := strings.TrimFunc(value, pythonSpace); label != "" {
			labels = append(labels, label)
		}
	}
	return labels
}

func refLabels(change map[string]any) []string {
	var values []string
	for _, raw := range list(change["refs"]) {
		values = append(values, text(asObject(raw)["label"]))
	}
	return trimmedLabels(values)
}

func contentLabels(raw any) []string {
	rows := list(raw)
	if rows == nil {
		rows = objectValues(raw)
	}
	var values []string
	for _, row := range rows {
		values = append(values, text(asObject(row)["content"]))
	}
	return trimmedLabels(values)
}

func transcriptExcerpt(row, change map[string]any) excerpt {
	var first excerpt
	var spellingSample map[string]any
	var transcripts, spans, spelling int
	for _, raw := range list(asObject(row["transcript_overlay"])["corrections"]) {
		item := asObject(raw)
		if truthy(item["undone"]) {
			continue
		}
		switch item["kind"] {
		case "transcript":
			before, old := item["before"].(string)
			after, next := item["after"].(string)
			if !old || !next {
				continue
			}
			transcripts++
			if before != after {
				if spans == 0 {
					first = changedExcerpt("transcript", before, after)
				}
				spans++
			}
		case "spelling":
			if spelling == 0 {
				spellingSample = item
			}
			spelling++
		}
	}
	if transcripts > 0 {
		first.occurrences = spans
		return first
	}
	return spellingExcerpt(change, spellingSample, spelling)
}

func spellingExcerpt(change, sample map[string]any, spelling int) excerpt {
	if change["edit_kind"] != "spelling" && spelling == 0 {
		return excerpt{}
	}
	before, after := text(change["before"]), text(change["after"])
	if before == "" {
		before = text(sample["before"])
	}
	if after == "" {
		after = text(sample["after"])
	}
	if before == "" || after == "" || before == after ||
		utf8.RuneCountInString(before) > 50 || utf8.RuneCountInString(after) > 50 {
		return excerpt{}
	}
	context := asObject(change["context"])
	main := contextIndex(context["main_index"])
	var total, textIndex int
	result := excerpt{field: "transcript", before: before, after: after}
	for _, segment := range list(context["segments"]) {
		speech, ok := asObject(segment)["text"].(string)
		if !ok {
			continue
		}
		count, offset := termMatches(speech, before)
		if count > 0 && (total == 0 || int64(textIndex) == main) {
			start := utf8.RuneCountInString(speech[:offset])
			_, result.left, result.right = window([]rune(speech), start, start+utf8.RuneCountInString(before))
		}
		total += count
		textIndex++
	}
	if total == 0 {
		return excerpt{}
	}
	result.occurrences = max(total, spelling)
	return result
}

func contextIndex(raw any) int64 {
	switch n := raw.(type) {
	case int64:
		return n
	case json.Number:
		if value, err := n.Int64(); err == nil {
			return value
		}
	case bool:
		if n {
			return 1
		}
		return 0
	}
	return -1
}

func termMatches(speech, term string) (count, first int) {
	for from := 0; from < len(speech); {
		relative := strings.Index(speech[from:], term)
		if relative == -1 {
			break
		}
		start := from + relative
		end := start + len(term)
		_, size := utf8.DecodeRuneInString(speech[start:])
		from = start + size
		if start > 0 {
			prev, _ := utf8.DecodeLastRuneInString(speech[:start])
			if pythonWord(prev) {
				continue
			}
		}
		next, _ := utf8.DecodeRuneInString(speech[end:])
		if pythonWord(next) {
			continue
		}
		if count == 0 {
			first = start
		}
		count++
		from = end
	}
	return count, first
}

func pythonWord(r rune) bool { return r == '_' || unicode.IsLetter(r) || unicode.IsNumber(r) }

func memoryExcerpt(row, change map[string]any) excerpt {
	edit, hygiene := asObject(row["memory_edit"]), asObject(row["memory_hygiene"])
	if edit == nil && hygiene == nil {
		switch text(change["edit_kind"]) {
		case "memory", "retire_memory", "supersede_memory":
		default:
			return excerpt{}
		}
	}
	before, old := memoryText(row["before"], false)
	after, next := edit["content"].(string)
	if !old {
		before, old = memoryText(hygiene["before"], false)
	}
	if !next {
		after, next = memoryText(hygiene["after"], true)
	}
	if !old {
		before, old = change["before"].(string)
	}
	if !next {
		after, next = change["after"].(string)
	}
	if !old || !next || before == after {
		return excerpt{}
	}
	return textExcerpt("content", before, after)
}

func memoryText(raw any, last bool) (string, bool) {
	if content, ok := asObject(raw)["content"].(string); ok {
		return content, true
	}
	rows := list(raw)
	if rows == nil {
		rows = objectValues(raw)
		if last {
			for i, j := 0, len(rows)-1; i < j; i, j = i+1, j-1 {
				rows[i], rows[j] = rows[j], rows[i]
			}
		}
	}
	for _, row := range rows {
		if content, ok := asObject(row)["content"].(string); ok {
			return content, true
		}
	}
	return "", false
}

func editExcerpt(row, change map[string]any) excerpt {
	for _, raw := range list(row["edits"]) {
		edit := asObject(raw)
		before, after := asObject(edit["before"]), asObject(edit["after"])
		for _, field := range []string{"structured.title", "user_title", "description", "name", "summary", "language", "content"} {
			old, hadOld := stateText(before[field])
			next, hasNext := stateText(after[field])
			if (old != next || hadOld != hasNext) && (hadOld || hasNext) {
				return textExcerpt(editField(field), old, next)
			}
		}
		old, _ := stateText(before["status"])
		next, _ := stateText(after["status"])
		if old != "" && next != "" && old != next {
			return textExcerpt("status", old, next)
		}
	}
	kind := text(change["edit_kind"])
	switch kind {
	case "title", "overview", "close_task", "memory", "retire_task", "set_language":
		before, after := text(change["before"]), text(change["after"])
		if before != after {
			return textExcerpt(editField(kind), before, after)
		}
	}
	return excerpt{}
}

func editField(kind string) string {
	switch kind {
	case "structured.title", "user_title":
		return "title"
	case "set_language":
		return "language"
	case "close_task":
		return "status"
	default:
		return kind
	}
}

func stateText(raw any) (string, bool) {
	state := asObject(raw)
	if state["present"] != true {
		return "", false
	}
	v, ok := state["value"].(string)
	return v, ok
}

func textExcerpt(field, before, after string) excerpt {
	if utf8.RuneCountInString(before) <= diffText && utf8.RuneCountInString(after) <= diffText {
		return excerpt{field: field, before: before, after: after, occurrences: 1}
	}
	return changedExcerpt(field, before, after)
}

func changedExcerpt(field, before, after string) excerpt {
	source, dest := []rune(before), []rune(after)
	prefix := 0
	for prefix < min(len(source), len(dest)) && source[prefix] == dest[prefix] {
		prefix++
	}
	suffix := 0
	for suffix < min(len(source), len(dest))-prefix && source[len(source)-1-suffix] == dest[len(dest)-1-suffix] {
		suffix++
	}
	span, left, right := window(source, prefix, len(source)-suffix)
	return excerpt{field: field, before: span, after: string(dest[prefix : len(dest)-suffix]), left: left, right: right, occurrences: 1}
}

func window(text []rune, start, end int) (span, left, right string) {
	end = min(end, start+diffSpan)
	return string(text[start:end]), string(text[max(0, start-diffContext):start]), string(text[end:min(len(text), end+diffContext)])
}

func finishDiff(change map[string]any, e excerpt) *review.ChangeDiff {
	limit := diffText
	if e.left != "" || e.right != "" {
		limit = diffSpan
	}
	before, after := clip(e.before, limit), clip(e.after, limit)
	if before == "" && after == "" {
		return nil
	}
	context := asObject(change["context"])
	sourceTitle := text(context["conversation_title"])
	if e.label == "" {
		e.label = sourceTitle
		if labels := refLabels(change); len(labels) > 0 {
			e.label = labels[0]
		}
	}
	occurrences := min(max(e.occurrences, 1), 10000)
	started, _ := wireDate(context["conversation_date"], true)
	return &review.ChangeDiff{
		Field: nonempty(flat(e.field, 64)), Before: nonempty(before), After: nonempty(after),
		ContextBefore: nonempty(clip(e.left, diffContext)), ContextAfter: nonempty(clip(e.right, diffContext)),
		Occurrences: &occurrences, TargetLabel: nonempty(flat(e.label, diffLabel)), SourceTitle: nonempty(flat(sourceTitle, 200)),
		SourceStartedAt: nonempty(started), GroupKey: nonempty(groupKey(e.field, before, after)),
	}
}

func nonempty(s string) *string {
	if s == "" {
		return nil
	}
	return &s
}

func groupKey(field, before, after string) string {
	label := flat(field, 32)
	fold := cases.Fold()
	token := label + "|" + fold.String(flat(before, 80)) + "|" + fold.String(flat(after, 80))
	if utf8.RuneCountInString(token) > 128 {
		sum := sha256.Sum256([]byte(token))
		return label + "|" + hex.EncodeToString(sum[:16])
	}
	return token
}

func clip(s string, limit int) string {
	s = strings.ReplaceAll(s, "\x00", "")
	count := 0
	for i := range s {
		if count == limit {
			return s[:i]
		}
		count++
	}
	return s
}

func flat(s string, limit int) string {
	return clip(strings.Join(strings.FieldsFunc(s, pythonSpace), " "), limit)
}

func pythonSpace(r rune) bool { return unicode.IsSpace(r) || (r >= 0x1c && r <= 0x1f) }
