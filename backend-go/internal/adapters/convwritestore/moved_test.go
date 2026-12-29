package convwritestore

import "testing"

func spoken(id string, start float64, text string) row {
	return row{"id": id, "start": start, "end": start + 1, "text": text}
}

func fix(index int, id string, start float64, before, after string) row {
	return row{"undone": false, "segment_index": float64(index), "segment_id": id, "start": start, "kind": "transcript", "before": before, "after": after, "change_id": "c-" + before}
}

// dependsOn is what an edit of segments[i] with this id depends on.
func dependsOn(t *testing.T, segments, entries []row, i int, id string) []string {
	t.Helper()
	change := (&edit{ID: "id", SegmentID: id, Text: "x"}).change(i, segments[i], linePlaces(segments), entries)
	deps, ok := change["depends_on"].([]string)
	if !ok {
		t.Fatal(change)
	}
	return deps
}

// A finished conversation can gain speech from before a corrected line.
func TestCorrectionFollowsItsLine(t *testing.T) {
	entries := []row{fix(0, "a", 0, "one", "first"), fix(0, "a", 0, "first", "second")}
	segments := []row{spoken("new", 0, "earlier"), spoken("a", 7.25, "one")}
	if err := applyEntries(segments, entries); err != nil {
		t.Fatal(err)
	}
	if segments[0]["text"] != "earlier" || segments[1]["text"] != "second" || segments[1]["original_text"] != "one" {
		t.Fatal(segments)
	}
	if deps := dependsOn(t, segments, entries, 1, "a"); len(deps) != 2 {
		t.Fatal("an edit of the moved line must depend on both earlier ones", deps)
	}
	if deps := dependsOn(t, segments, entries, 0, "new"); len(deps) != 0 {
		t.Fatal("the new line has the old place, not the old corrections", deps)
	}
	if applyEntries([]row{spoken("a", 7.25, "other words")}, entries) == nil {
		t.Fatal("changed speech must still refuse")
	}
	if applyEntries([]row{spoken("new", 0, "one")}, entries) == nil {
		t.Fatal("a line that is gone must still refuse")
	}
}

func TestLinesOneIDCannotNameKeepPlaceAndStart(t *testing.T) {
	twins := func(shift float64) []row {
		return []row{spoken("t", shift, "same"), spoken("t", 5+shift, "same")}
	}
	segments := twins(0)
	if err := applyEntries(segments, []row{fix(1, "t", 5, "same", "fixed")}); err != nil || segments[0]["text"] != "same" || segments[1]["text"] != "fixed" {
		t.Fatal(err, segments)
	}
	// Two lines share the id: a correction of one says nothing about the other.
	entries := []row{fix(1, "t", 5, "same", "fixed")}
	if deps := dependsOn(t, segments, entries, 0, "t"); len(deps) != 0 {
		t.Fatal(deps)
	}
	if deps := dependsOn(t, segments, entries, 1, "t"); len(deps) != 1 {
		t.Fatal(deps)
	}
	if applyEntries(twins(1), []row{fix(1, "t", 5, "same", "fixed")}) == nil {
		t.Fatal("a moved line without an id of its own must refuse")
	}
}

func TestPackedMutationResponse(t *testing.T) {
	for _, data := range []string{"z1:eJxzUHFgAAEH9QMQWpMBQms3gGkAOpEDIA==", "z1:bad"} {
		file := row{"chunk_timestamps": []any{10.1249, 12.5}, "chunk_spans": data}
		body, err := (Store{}).snapshot("u", "c", row{"audio_files": []any{file}})
		if err != nil || file["chunk_spans"] != data {
			t.Fatalf("snapshot failed or changed storage: %v", err)
		}
		files, _ := body["audio_files"].([]any)
		if data == "z1:bad" {
			if body["audio_status"] != "sound unavailable" || len(files) != 0 {
				t.Fatal("did not isolate damaged audio")
			}
			continue
		}
		if len(files) != 1 {
			t.Fatal("lost file")
		}
		spans, _ := obj(files[0])["chunk_spans"].([]any)
		if len(spans) != 2 || obj(spans[0])["start"] != 10.125 {
			t.Fatal("missing logical spans")
		}
	}
}
