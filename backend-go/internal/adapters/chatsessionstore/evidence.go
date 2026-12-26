package chatsessionstore

import (
	"bytes"
	"slices"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// evidenceWord is ChatEvidenceReference's kind and state normalisation: stripped, lowered,
// and "unknown" outside the literal's values.
func evidenceWord(raw string, known ...string) string {
	word := strings.ToLower(pyStrip(raw))
	if slices.Contains(known, word) {
		return word
	}
	return "unknown"
}

// projectEvidence is evidence: Optional[ChatEvidenceEnvelope] = None.
func projectEvidence(raw any) (any, bool) {
	if raw == nil {
		return nil, true
	}
	envelope, ok := raw.(map[string]any)
	if !ok {
		return nil, false
	}
	schema := int64(1)
	if value, present := envelope["schema_version"]; present {
		n, intOK := laxInt(value)
		if !intOK || n < 1 || n > 2_147_483_647 {
			return nil, false
		}
		schema = n
	}
	request, ok := optionalBounded(envelope, "request_id", 256)
	if !ok {
		return nil, false
	}
	refs := []any{}
	if value, present := envelope["references"]; present {
		items, listOK := value.([]any)
		if !listOK || len(items) > 24 {
			return nil, false
		}
		seen := map[string]bool{}
		for _, item := range items {
			ref, id, refOK := projectReference(item)
			if !refOK || seen[id] {
				return nil, false
			}
			seen[id] = true
			if schema != 1 {
				ref["kind"], ref["state"] = "unknown", "unknown"
			}
			refs = append(refs, ref)
		}
	}
	return map[string]any{"schema_version": schema, "request_id": request, "references": refs}, true
}

// projectReference is ChatEvidenceReference with its validators; it returns the stripped id.
func projectReference(raw any) (map[string]any, string, bool) {
	ref, ok := raw.(map[string]any)
	if !ok {
		return nil, "", false
	}
	id, ok := ref["id"].(string)
	if n := utf8.RuneCountInString(id); !ok || n < 1 || n > 256 {
		return nil, "", false
	}
	kind, kindOK := ref["kind"].(string)
	state, stateOK := ref["state"].(string)
	if id = pyStrip(id); id == "" || !kindOK || !stateOK {
		return nil, "", false
	}
	kind = evidenceWord(kind, "conversation_summary", "conversation_segment", "screen", "keyframe", "request")
	out := map[string]any{"id": id, "kind": kind,
		"state": evidenceWord(state, "available", "loading", "offline", "pruned", "failed")}
	if !referenceTexts(ref, out) || !referenceTimes(ref, out) || !referenceMetadata(ref, out) {
		return nil, "", false
	}
	switch kind {
	case "conversation_summary":
		ok = out["conversation_id"] != nil
	case "conversation_segment":
		ok = out["conversation_id"] != nil && out["segment_id"] != nil
	case "screen", "keyframe":
		ok = out["frame_id"] != nil
	case "request":
		ok = out["request_id"] != nil
	}
	return out, id, ok
}

func referenceTexts(ref, out map[string]any) bool {
	for _, field := range []struct {
		name  string
		limit int
	}{{"title", 160}, {"summary", 600}, {"conversation_id", 256}, {"segment_id", 256}, {"frame_id", 256},
		{"request_id", 256}, {"error_code", 128}, {"error_message", 600}} {
		value, ok := optionalBounded(ref, field.name, field.limit)
		if !ok {
			return false
		}
		out[field.name] = value
	}
	return true
}

// referenceTimes is the three Optional[int] = Field(None, ge=0) times, end not before start.
func referenceTimes(ref, out map[string]any) bool {
	times := map[string]int64{}
	for _, name := range []string{"start_ms", "end_ms", "captured_at_ms"} {
		out[name] = nil
		if value, present := ref[name]; present && value != nil {
			n, ok := laxInt(value)
			if !ok || n < 0 {
				return false
			}
			out[name], times[name] = n, n
		}
	}
	start, hasStart := times["start_ms"]
	end, hasEnd := times["end_ms"]
	return !hasStart || !hasEnd || end >= start
}

// referenceMetadata is metadata: Dict[str, Any] with at most 16 keys and 2,000 characters.
func referenceMetadata(ref, out map[string]any) bool {
	metadata := map[string]any{}
	if value, present := ref["metadata"]; present {
		m, ok := value.(map[string]any)
		if !ok {
			return false
		}
		metadata = m
	}
	size, ok := sortedCompactLength(metadata)
	if !ok || len(metadata) > 16 || size > 2000 {
		return false
	}
	out["metadata"] = pyValue(metadata)
	return true
}

// optionalBounded is Optional[str] = Field(None, max_length=n) whose validator strips it to
// None when blank. The length is checked before the strip, as Pydantic orders them.
func optionalBounded(fields map[string]any, name string, limit int) (any, bool) {
	value, present := fields[name]
	if !present || value == nil {
		return nil, true
	}
	text, ok := value.(string)
	if !ok || utf8.RuneCountInString(text) > limit {
		return nil, false
	}
	if text = pyStrip(text); text == "" {
		return nil, true
	}
	return text, true
}

// sortedCompactLength is len(json.dumps(metadata, sort_keys=True, separators=(',', ':'))),
// ASCII-escaped as json.dumps does; false where json.dumps raises.
func sortedCompactLength(value any) (int, bool) {
	switch v := value.(type) {
	case nil:
		return 4, true
	case bool:
		return len(strconv.FormatBool(v)), true
	case int64:
		return len(strconv.FormatInt(v, 10)), true
	case float64:
		return len(pyvalue.Float(v)), true
	case string:
		return pyStringLength(v), true
	case []any:
		total := 2 + max(len(v)-1, 0)
		for _, item := range v {
			n, ok := sortedCompactLength(item)
			if !ok {
				return 0, false
			}
			total += n
		}
		return total, true
	case map[string]any:
		total := 2 + max(len(v)-1, 0)
		for key, item := range v {
			n, ok := sortedCompactLength(item)
			if !ok {
				return 0, false
			}
			total += pyStringLength(key) + 1 + n
		}
		return total, true
	default:
		return 0, false
	}
}

func pyStringLength(s string) int {
	var b bytes.Buffer
	pyvalue.WriteString(&b, s)
	return b.Len()
}
