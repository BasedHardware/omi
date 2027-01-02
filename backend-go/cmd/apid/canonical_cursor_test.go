package main

import (
	"testing"
	"time"
)

// TestCanonicalCursorMatchesPython pins _canonical_graph_cursor_secret and
// _canonical_graph_cursor_ttl_seconds: the shared secret, and a TTL of 600 s unless the
// variable holds an integer, floored at 1.
func TestCanonicalCursorMatchesPython(t *testing.T) {
	for raw, want := range map[string]time.Duration{
		"": 600 * time.Second, "\t30\n": 30 * time.Second, "0": time.Second, "-5": time.Second,
		"abc": 600 * time.Second, "1.5": 600 * time.Second, "86400": 86400 * time.Second,
	} {
		env := map[string]string{"MEMORY_V3_CURSOR_SECRET": "shared", "MEMORY_V3_CURSOR_TTL_SECONDS": raw}
		key, ttl := canonicalCursor(func(name string) string { return env[name] })
		if key != "shared" || ttl != want {
			t.Errorf("TTL %q: key %q, ttl %v, want %v", raw, key, ttl, want)
		}
	}
	if key, _ := canonicalCursor(func(string) string { return "" }); key != "" {
		t.Fatalf("no secret gave key %q", key)
	}
}
