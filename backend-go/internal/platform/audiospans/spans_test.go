package audiospans

import (
	"maps"
	"slices"
	"testing"
)

// Generated with the Python writer from two spans on a clock distinct from the lookup keys.
const packed = "z1:eJxzUHFgAAEH9QMQWpMBQms3gGkAOpEDIA=="

func TestPackedSpans(t *testing.T) {
	keys := []any{10.1249, 12.5}
	original := map[string]any{"chunk_timestamps": keys, "chunk_spans": packed}
	row := map[string]any{"audio_files": []any{original}}
	if err := Expand(row, nil); err != nil {
		t.Fatal(err)
	}
	files, ok := row["audio_files"].([]any)
	if !ok || len(files) != 1 {
		t.Fatal("missing files")
	}
	got, ok := files[0].(map[string]any)
	if !ok {
		t.Fatal("invalid file")
	}
	stamps, ok := got["chunk_timestamps"].([]any)
	if !ok || !slices.Equal(stamps, keys) || original["chunk_spans"] != packed {
		t.Fatal("lookup keys or original changed")
	}
	spans, ok := got["chunk_spans"].([]any)
	if !ok || len(spans) != 2 {
		t.Fatal("missing spans")
	}
	for i, want := range []map[string]any{{"start": 10.125, "end": 11.875}, {"start": 12.5, "end": 13.75}} {
		span, valid := spans[i].(map[string]any)
		if !valid || !maps.Equal(span, want) {
			t.Fatal("wrong span")
		}
	}
	for _, bad := range []string{"z2:", "z1:!!!", packed[:len(packed)-4], packed + "AAAA"} {
		if _, err := File(map[string]any{"chunk_spans": bad, "chunk_timestamps": keys}, nil); err == nil {
			t.Fatal("accepted corrupt data")
		}
	}
}
