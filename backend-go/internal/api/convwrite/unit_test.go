package convwrite

import (
	"testing"
	"time"
)

func TestCompactLockedCard(t *testing.T) {
	row := map[string]any{"is_locked": true, "v3_recording_ids": []any{"a"}, "v3_capture_device_id": "ios_12345678", "created_at": time.Unix(1, 123000000)}
	out := compact(row)
	if len(out) != 8 || out["is_locked"] != true || out["created_at"] != "1970-01-01T00:00:01.123000Z" {
		t.Fatal(out)
	}
}
