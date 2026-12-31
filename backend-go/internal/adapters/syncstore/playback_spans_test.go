package syncstore

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestPackedPlaybackRow(t *testing.T) {
	bench := docstoretest.Open(t)
	read := PlaybackRow(bench.Store, func(docstore.TenantReadTx, string, map[string]any) (bool, error) { return true, nil }, nil)
	f := map[string]any{"chunk_timestamps": []any{10.1249, 12.5}, "chunk_spans": "z1:eJxzUHFgAAEH9QMQWpMBQms3gGkAOpEDIA=="}
	r := bench.Raw.Doc("users/u/conversations/c")
	for _, valid := range []bool{true, false} {
		if !valid {
			f["chunk_spans"] = "z1:bad"
		}
		if _, err := r.Set(t.Context(), map[string]any{"audio_files": []any{f}}); err != nil {
			t.Fatal(err)
		}
		row, err := read(t.Context(), apitest.CallForTest(t, "u"), "c", false)
		if !valid {
			if err != nil || row == nil {
				t.Fatal("damaged playback failed the entire request", err)
			}
			continue
		}
		if err != nil || row == nil {
			t.Fatal("read", err)
		}
		files, ok := row["audio_files"].([]any)
		if !ok || len(files) != 1 {
			t.Fatal("missing files")
		}
		file, ok := files[0].(map[string]any)
		if !ok {
			t.Fatal("invalid file")
		}
		spans, ok := file["chunk_spans"].([]any)
		if !ok || len(spans) != 2 {
			t.Fatal("missing playback spans")
		}
	}
}
