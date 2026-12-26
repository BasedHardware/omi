package integrations

import (
	"strconv"
	"strings"
)

// JobView decodes the shared list, detail and post-cancellation response.
func JobView(row map[string]any, detail bool) (ImportJob, bool) {
	var out ImportJob
	id, state := text(row["id"]), text(row["status"])
	if id == nil {
		return out, false
	}
	out.ID = *id
	if raw, present := row["cancellation_pending"]; present {
		var ok bool
		out.CancellationPending, ok = storedBool(raw)
		if !ok {
			return out, false
		}
	}
	if state == nil || !JobStatus(*state) {
		if !detail {
			return out, false
		}
		out.Status = "failed"
	} else {
		out.Status = *state
	}
	if source := text(row["source_type"]); source != nil && (*source == "limitless" || *source == "transcript_files") {
		out.SourceType = source
	}
	out.CreatedAt, out.Error = text(row["created_at"]), text(row["error"])
	if row["created_at"] != nil && out.CreatedAt == nil || row["error"] != nil && out.Error == nil {
		return out, false
	}
	valid := jobCounters(row, &out)
	return out, valid
}

func jobCounters(row map[string]any, out *ImportJob) bool {
	for name, dest := range map[string]**int64{"total_files": &out.TotalFiles, "processed_files": &out.ProcessedFiles,
		"conversations_created": &out.ConversationsCreated, "conversations_skipped": &out.ConversationsSkipped} {
		if row[name] != nil {
			*dest = storedInteger(row[name])
			if *dest == nil {
				return false
			}
		}
	}
	return true
}

func storedBool(raw any) (bool, bool) {
	if v, ok := raw.(bool); ok {
		return v, true
	}
	switch n := raw.(type) {
	case int64:
		return n == 1, n == 0 || n == 1
	case float64:
		return n == 1, n == 0 || n == 1
	case string:
		switch strings.ToLower(n) {
		case "1", "true", "t", "yes", "y", "on":
			return true, true
		case "0", "false", "f", "no", "n", "off":
			return false, true
		}
	}
	return false, false
}

func text(value any) *string {
	if v, ok := value.(string); ok {
		return &v
	}
	return nil
}

func storedInteger(value any) *int64 {
	switch v := value.(type) {
	case int64:
		return &v
	case float64:
		if n := int64(v); float64(n) == v {
			return &n
		}
	case string:
		if n, err := strconv.ParseInt(strings.TrimSpace(v), 10, 64); err == nil {
			return &n
		}
	case bool:
		var n int64
		if v {
			n = 1
		}
		return &n
	}
	return nil
}
