package chatread

import (
	"encoding/json"
	"math"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

// Python serializes Message datetimes through Pydantic and share timestamps
// through datetime.isoformat(). The latter spells UTC as +00:00.
func timestamp(value any, shared bool) (string, bool) {
	var t time.Time
	naive := false
	switch v := value.(type) {
	case time.Time:
		t = v.UTC()
	case int64:
		t = epoch(float64(v))
	case float64:
		t = epoch(v)
	case string:
		if n, err := strconv.ParseFloat(v, 64); err == nil {
			t = epoch(n)
			break
		}
		var err error
		v = strings.Replace(v, " ", "T", 1)
		if t, err = time.Parse(time.RFC3339Nano, v); err != nil {
			naive = true
			if t, err = time.Parse("2006-01-02T15:04:05", v); err != nil {
				if t, err = time.Parse(time.DateOnly, v); err != nil {
					return "", false
				}
			}
		}
	default:
		return "", false
	}
	if t.Year() < 1 || t.Year() > 9999 {
		return "", false
	}
	layout := "2006-01-02T15:04:05"
	if t.Nanosecond() >= 1000 {
		layout += ".000000"
	}
	if !naive {
		if shared {
			layout += "-07:00"
		} else {
			layout += "Z07:00"
		}
	}
	return t.Format(layout), true
}

func epoch(v float64) time.Time {
	if math.Abs(v) > 2e10 {
		v /= 1000
	}
	sec, frac := math.Modf(v)
	return time.Unix(int64(sec), int64(math.Round(frac*1e6))*1000).UTC()
}

func fields(src row, required, optional string) (row, bool) {
	dst := row{}
	for k := range strings.FieldsSeq(required) {
		s, ok := src[k].(string)
		if !ok {
			return nil, false
		}
		dst[k] = s
	}
	for k := range strings.FieldsSeq(optional) {
		if _, ok := src[k].(string); !ok && src[k] != nil {
			return nil, false
		}
		dst[k] = src[k]
	}
	return dst, true
}

func list(src row, key string) ([]any, bool) {
	raw, exists := src[key]
	if !exists {
		return []any{}, true
	}
	items, ok := raw.([]any)
	return items, ok
}

func (p Ports) message(uid string, raw row, shared bool) (row, bool) {
	m, ok := fields(raw, "id text sender type", "app_id plugin_id report_reason chat_session_id session_id data_protection_level langsmith_run_id prompt_name prompt_commit metadata client_message_id message_source")
	if !ok || m["sender"] != "ai" && m["sender"] != "human" || m["type"] != "text" && m["type"] != "day_summary" {
		return nil, false
	}
	if m["created_at"], ok = timestamp(raw["created_at"], shared); !ok {
		return nil, false
	}
	if m["data_protection_level"] == "enhanced" {
		text := optional[string](m["text"])
		if plain, err := p.Codec.Open(uid, text); err == nil && utf8.Valid(plain) {
			m["text"] = string(plain)
		}
	}
	if m["app_id"] != nil {
		m["plugin_id"] = m["app_id"]
	} else {
		m["app_id"] = m["plugin_id"]
	}
	if !scalars(m, raw) || !relations(m, raw) {
		return nil, false
	}
	if m["evidence"], ok = evidence(raw["evidence"]); !ok {
		return nil, false
	}
	if _, ok := raw["chart_data"].(row); !ok && raw["chart_data"] != nil {
		return nil, false
	}
	m["chart_data"] = chart(raw["chart_data"])
	return m, true
}

func scalars(m, raw row) bool {
	for _, k := range []string{"from_external_integration", "reported"} {
		m[k] = false
		if v, exists := raw[k]; exists {
			b, ok := boolean(v)
			if !ok {
				return false
			}
			m[k] = b
		}
	}
	for _, k := range []string{"rating", "journal_revision"} {
		n, ok := integer(raw[k])
		if !ok {
			return false
		}
		m[k] = n
	}
	return true
}

func boolean(v any) (bool, bool) {
	switch v {
	case true, int64(1), float64(1):
		return true, true
	case false, int64(0), float64(0):
		return false, true
	}
	s := optional[string](v)
	switch strings.ToLower(s) {
	case "yes", "on", "y", "t", "1", "true":
		return true, true
	case "no", "off", "n", "f", "0", "false":
		return false, true
	}
	return false, false
}

func integer(v any) (any, bool) {
	switch n := v.(type) {
	case nil, int64:
		return n, true
	case float64:
		return int64(n), float64(int64(n)) == n
	case string:
		i, err := strconv.ParseInt(strings.TrimSpace(n), 10, 64)
		return i, err == nil
	case bool:
		if n {
			return int64(1), true
		}
		return int64(0), true
	default:
		return nil, false
	}
}

func relations(m, raw row) bool {
	for _, k := range []string{"files_id", "memories_id"} {
		ids, ok := list(raw, k)
		if !ok {
			return false
		}
		for _, id := range ids {
			if _, ok := id.(string); !ok {
				return false
			}
		}
		m[k] = ids
	}
	for _, k := range []string{"files", "memories"} {
		items, ok := list(raw, k)
		if !ok {
			return false
		}
		projected := make([]row, 0, len(items))
		for _, item := range items {
			doc := optional[row](item)
			entry, valid := attachment(k, doc)
			if !valid {
				return false
			}
			projected = append(projected, entry)
		}
		m[k] = projected
	}
	return content(m, raw)
}
func content(m, raw row) bool {
	blocks, ok := list(raw, "content_blocks")
	if !ok {
		return false
	}
	if _, exists := raw["content_blocks"]; !exists {
		var meta row
		s := optional[string](raw["metadata"])
		if json.Unmarshal([]byte(s), &meta) == nil {
			if legacy, ok := meta["content_blocks"].([]any); ok {
				blocks = legacy
			}
		}
	}
	for _, b := range blocks {
		if _, ok := b.(row); !ok {
			return false
		}
	}
	m["content_blocks"] = blocks
	return true
}

func attachment(key string, doc row) (row, bool) {
	created, ok := timestamp(doc["created_at"], false)
	if !ok {
		return nil, false
	}
	if key == "memories" {
		structured := optional[row](doc["structured"])
		summary, valid := fields(structured, "title emoji", "")
		id, exists := doc["id"].(string)
		return row{"id": id, "created_at": created, "structured": summary}, valid && exists
	}
	f, ok := fields(doc, "id name mime_type openai_file_id", "thumbnail thumb_name")
	if !ok {
		return nil, false
	}
	f["created_at"] = created
	for _, k := range []string{"thumbnail", "thumb_name"} {
		if _, exists := doc[k]; !exists {
			f[k] = ""
		}
	}
	f["video"], ok = video(doc["video"])
	return f, ok
}

func video(raw any) (any, bool) {
	if raw == nil {
		return nil, true
	}
	v := optional[row](raw)
	duration, ok := decimal(v["duration_seconds"])
	if !ok {
		return nil, false
	}
	out := row{"duration_seconds": duration, "strip_file_id": "", "transcript": "", "strip_columns": 0, "strip_cell_width": 0, "strip_cell_height": 0}
	for _, key := range []string{"frame_times", "strip_times"} {
		items, valid := list(v, key)
		if !valid {
			return nil, false
		}
		times := make([]float64, len(items))
		for i, item := range items {
			if times[i], ok = decimal(item); !ok {
				return nil, false
			}
		}
		out[key] = times
	}
	return videoDetails(out, v)
}
func videoDetails(out, v row) (any, bool) {
	var ok bool
	for _, key := range []string{"strip_file_id", "transcript"} {
		if x, set := v[key]; set {
			if out[key], ok = x.(string); !ok {
				return nil, false
			}
		}
	}
	for _, key := range []string{"strip_columns", "strip_cell_width", "strip_cell_height"} {
		if x, set := v[key]; set {
			if out[key], ok = integer(x); !ok || x == nil {
				return nil, false
			}
		}
	}
	return out, true
}

func decimal(v any) (float64, bool) {
	switch x := v.(type) {
	case float64:
		return x, !math.IsNaN(x) && !math.IsInf(x, 0)
	case int64:
		return float64(x), true
	case string:
		n, err := strconv.ParseFloat(x, 64)
		return n, err == nil && !math.IsNaN(n) && !math.IsInf(n, 0)
	default:
		return 0, false
	}
}

func optional[T any](v any) T {
	if value, ok := v.(T); ok {
		return value
	}
	var zero T
	return zero
}
