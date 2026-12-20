package screenframestore

import (
	"encoding/json"
	"fmt"
	"math"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func (s Store) selection(owner string, doc map[string]any) *string {
	start := stamp(doc, "started_at")
	if start.IsZero() {
		return nil
	}
	segments := s.segments(owner, doc)
	lo, hi := bounds(segments)
	if lo >= hi {
		return nil
	}
	lower := start.Add(time.Duration(math.RoundToEven(lo*1e6)) * time.Microsecond)
	upper := start.Add(time.Duration(math.RoundToEven(hi*1e6)) * time.Microsecond)
	if !trustedOrigin(doc, upper) {
		return nil
	}
	value := fmt.Sprintf("meeting-content-v1:%d:%d", roundedMillis(lower), roundedMillis(upper))
	return &value
}

func roundedMillis(t time.Time) int64 {
	return int64(math.RoundToEven(float64(t.UnixMilli()) + float64(t.Nanosecond()%int(time.Millisecond))/1e6))
}

func trustedOrigin(doc map[string]any, upper time.Time) bool {
	timeline := field[map[string]any](doc, "audio_timeline")
	external := field[map[string]any](doc, "external_data")
	if integer(timeline, "version") == 2 || text(external, "from_segments_client_session_id") != "" {
		return true
	}
	finish := stamp(doc, "finished_at")
	return !finish.IsZero() && upper.Sub(finish).Abs() <= 30*time.Second
}

func (s Store) segments(owner string, doc map[string]any) []json.RawMessage {
	compressed := boolField(doc, "transcript_segments_compressed", false)
	raw, err := json.Marshal(doc["transcript_segments"])
	if err != nil {
		return nil
	}
	segments, err := s.Codec.Decode(owner, crypt.Transcript{Segments: raw, Compressed: compressed})
	if err != nil {
		return nil
	}
	return segments
}

func bounds(segments []json.RawMessage) (float64, float64) {
	lo, hi := math.Inf(1), 0.0
	for _, raw := range segments {
		var item struct {
			Text  string   `json:"text"`
			Start *float64 `json:"start"`
			End   *float64 `json:"end"`
		}
		if json.Unmarshal(raw, &item) != nil || strings.TrimSpace(item.Text) == "" || item.Start == nil || item.End == nil {
			continue
		}
		if start, end := *item.Start, *item.End; start >= 0 && end > start && end < float64(math.MaxInt64)/float64(time.Second) {
			lo, hi = min(lo, start), max(hi, end)
		}
	}
	return lo, hi
}

func number(v any) float64 {
	switch n := v.(type) {
	case int64:
		return float64(n)
	case float64:
		return n
	default:
		return 0
	}
}
