package chatread

import (
	"encoding/json"
	"slices"
	"strings"
	"unicode/utf8"
)

func chart(value any) any {
	raw := optional[row](value)
	out, valid := fields(raw, "chart_type title", "x_label y_label")
	datasets, ok := raw["datasets"].([]any)
	if !valid || !ok || out["chart_type"] != "bar" && out["chart_type"] != "line" {
		return value
	}
	sets := make([]row, 0, len(datasets))
	for _, item := range datasets {
		dataset := optional[row](item)
		set, valid := fields(dataset, "label", "color")
		points, ok := dataset["data_points"].([]any)
		if !ok || !valid {
			return value
		}
		data := make([]row, 0, len(points))
		for _, point := range points {
			p := optional[row](point)
			label, ok := p["label"].(string)
			n, valid := decimal(p["value"])
			if !ok || !valid {
				return value
			}
			data = append(data, row{"label": label, "value": n})
		}
		set["data_points"] = data
		sets = append(sets, set)
	}
	out["datasets"] = sets
	return out
}

func evidence(value any) (any, bool) {
	if value == nil {
		return nil, true
	}
	raw, ok := value.(row)
	if !ok {
		return nil, false
	}
	version := int64(1)
	if v, set := raw["schema_version"]; set {
		i, _ := integer(v)
		version = optional[int64](i)
	}
	refs, ok := list(raw, "references")
	if !ok || len(refs) > 24 || version < 1 || version > 2147483647 {
		return nil, false
	}
	result := make([]row, 0, len(refs))
	seen := map[any]bool{}
	for _, v := range refs {
		r := optional[row](v)
		ref, valid := reference(r)
		if !valid || seen[ref["id"]] {
			return nil, false
		}
		seen[ref["id"]] = true
		if version != 1 {
			ref["kind"], ref["state"] = "unknown", "unknown"
		}
		result = append(result, ref)
	}
	request, ok := trimmed(raw["request_id"], 256)
	return row{"schema_version": version, "request_id": request, "references": result}, ok
}

func trimmed(v any, limit int) (any, bool) {
	if v == nil {
		return nil, true
	}
	s, ok := v.(string)
	if !ok || utf8.RuneCountInString(s) > limit {
		return nil, false
	}
	if s = strings.TrimSpace(s); s == "" {
		return nil, true
	}
	return s, true
}

func reference(raw row) (row, bool) {
	id, ok := trimmed(raw["id"], 256)
	if !ok || id == nil {
		return nil, false
	}
	ref := row{"id": id, "metadata": row{}}
	for k, values := range map[string][]string{"kind": {"conversation_summary", "conversation_segment", "screen", "keyframe", "request"}, "state": {"available", "loading", "offline", "pruned", "failed"}} {
		s, valid := raw[k].(string)
		if !valid {
			return nil, false
		}
		s = strings.ToLower(strings.TrimSpace(s))
		if !slices.Contains(values, s) {
			s = "unknown"
		}
		ref[k] = s
	}
	for k, n := range map[string]int{"title": 160, "summary": 600, "conversation_id": 256, "segment_id": 256, "frame_id": 256, "request_id": 256, "error_code": 128, "error_message": 600} {
		if ref[k], ok = trimmed(raw[k], n); !ok {
			return nil, false
		}
	}
	if v, set := raw["metadata"]; set {
		meta, valid := v.(row)
		data, err := json.Marshal(meta)
		if !valid || err != nil || len(meta) > 16 || len(data) > 2000 {
			return nil, false
		}
		ref["metadata"] = meta
	}
	return ref, validReference(ref, raw)
}

func validReference(ref, raw row) bool {
	for _, k := range []string{"start_ms", "end_ms", "captured_at_ms"} {
		i, ok := integer(raw[k])
		n := optional[int64](i)
		if !ok || n < 0 {
			return false
		}
		ref[k] = i
	}
	start := optional[int64](ref["start_ms"])
	if end, set := ref["end_ms"].(int64); set && end < start {
		return false
	}
	switch ref["kind"] {
	case "conversation_summary":
		return ref["conversation_id"] != nil
	case "conversation_segment":
		return ref["conversation_id"] != nil && ref["segment_id"] != nil
	case "request":
		return ref["request_id"] != nil
	case "screen", "keyframe":
		return ref["frame_id"] != nil
	default:
		return true
	}
}
