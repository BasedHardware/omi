package transcriptparts

import (
	"encoding/json"
	"slices"
	"strings"
	"time"
)

const (
	dueField  = "transcript_retirement_oldest_at"
	maxQueued = 128
)

// Retiring lists the previous live parts the next manifest no longer names, as superseded.
func Retiring(previous, next []string) []string {
	var out []string
	for _, id := range previous {
		if !slices.Contains(next, id) {
			out = append(out, id)
		}
	}
	return out
}

// PlanMarker is plan_marker: the retirement marker that queues every retiring part with a
// fresh commit time. marker is the stored marker, or nil when there is none, and now stands
// for the server timestamp the caller writes. It refuses an invalid or full queue.
func PlanMarker(marker map[string]any, retiring []string, now any) (map[string]any, error) {
	queued := map[string]time.Time{}
	if marker != nil {
		var err error
		if queued, err = readQueue(marker); err != nil {
			return nil, err
		}
	}
	union := map[string]bool{}
	for id := range queued {
		union[id] = true
	}
	for _, id := range retiring {
		union[id] = true
	}
	if len(union) > maxQueued {
		return nil, ErrInvalid
	}
	parts := map[string]any{}
	oldest := now
	var first time.Time
	for id, stamp := range queued {
		if slices.Contains(retiring, id) {
			continue
		}
		parts[id] = stamp
		if first.IsZero() || stamp.Before(first) {
			first = stamp
		}
	}
	if !first.IsZero() {
		oldest = first
	}
	for _, id := range retiring {
		parts[id] = now
	}
	return map[string]any{"parts": parts, dueField: oldest}, nil
}

// readQueue is _queued: 1 to 128 part IDs with timestamps, due at the oldest.
func readQueue(marker map[string]any) (map[string]time.Time, error) {
	raw, ok := marker["parts"].(map[string]any)
	if !ok || len(raw) == 0 || len(raw) > maxQueued {
		return nil, ErrInvalid
	}
	queued := make(map[string]time.Time, len(raw))
	var oldest time.Time
	for id, value := range raw {
		stamp, isTime := value.(time.Time)
		if !digestPattern.MatchString(id) || !isTime || stamp.IsZero() {
			return nil, ErrInvalid
		}
		queued[id] = stamp
		if oldest.IsZero() || stamp.Before(oldest) {
			oldest = stamp
		}
	}
	if due, isTime := marker[dueField].(time.Time); !isTime || !due.Equal(oldest) {
		return nil, ErrInvalid
	}
	return queued, nil
}

// DocumentBytes is estimate_firestore_document_bytes (utils/firestore_document_size.py):
// Firestore's documented size of the document at path with these top-level fields. A value
// of a type it cannot size counts as its JSON encoding.
func DocumentBytes(path string, fields map[string]any) int {
	name := 16
	for segment := range strings.SplitSeq(path, "/") {
		name += len(segment) + 1
	}
	return name + valueBytes(fields)
}

func valueBytes(value any) int {
	switch v := value.(type) {
	case nil, bool:
		return 1
	case string:
		return len(v) + 1
	case []byte:
		return len(v)
	case int, int64, float64, json.Number, time.Time:
		return 8
	case []int64:
		return 8 * len(v)
	case []float64:
		return 8 * len(v)
	case []string:
		n := 0
		for _, s := range v {
			n += len(s) + 1
		}
		return n
	case []any:
		n := 0
		for _, item := range v {
			n += valueBytes(item)
		}
		return n
	case []map[string]any:
		n := 0
		for _, item := range v {
			n += valueBytes(item)
		}
		return n
	case map[string]any:
		n := 32
		for key, item := range v {
			n += len(key) + 1 + valueBytes(item)
		}
		return n
	}
	raw, err := json.Marshal(value)
	if err != nil {
		return 8
	}
	return len(raw)
}
