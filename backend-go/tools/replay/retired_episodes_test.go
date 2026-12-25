package main

import "testing"

func TestRetiredEpisodeProjectionPreservesHomeAndUnknownFields(t *testing.T) {
	python, goRun := ruleRun(), ruleRun()
	const retiredLink = "users/u/episode_links/old"
	const mixedLink = "users/u/episode_links/c"
	const fence = "users/u/episode_links/recorded_timeline"
	const control = "users/u/episode_links/home_feed_control"
	python.Document = map[string]any{"episode_id": "old"}
	goRun.Document = map[string]any{}
	python.Derived["users/u/episodes/old"] = map[string]any{"created_at": "legacy", "home_content_epoch": "legacy"}
	python.Derived["users/u/episode_segment_receipts/old"] = map[string]any{"episode_id": "old"}
	python.Derived[fence] = map[string]any{"version": 2}
	python.Derived[retiredLink] = map[string]any{"attach_completed": true, "episode_id": "old"}
	python.Derived[mixedLink] = map[string]any{"home_dirty": true, "episode_id": "old"}
	goRun.Derived[mixedLink] = map[string]any{"home_dirty": true}
	if diffs := compareObservations(python, goRun); len(diffs) != 0 {
		t.Fatalf("retired episode data generated findings: %+v", diffs)
	}
	if mustMap(python.Derived[mixedLink])["episode_id"] != "old" {
		t.Fatal("comparison mutated the raw evidence")
	}

	delete(goRun.Derived, mixedLink)
	mustMap(python.Derived[fence])["home_dirty"] = true
	python.Derived[control] = map[string]any{"ready": true}
	python.Derived["users/u/episode_links/unknown"] = map[string]any{"unknown_field": true}
	diffs := compareObservations(python, goRun)
	for _, path := range []string{mixedLink, control, fence, "users/u/episode_links/unknown"} {
		if !hasUnexplainedAt(diffs, "/derived_documents/"+escapePointer(path)) {
			t.Fatalf("live or unknown document %s was excluded: %+v", path, diffs)
		}
	}
}

func TestRetiredConversationEpisodeIDRequiresGoAbsentOrNull(t *testing.T) {
	python, goRun := ruleRun(), ruleRun()
	python.Document = map[string]any{"episode_id": "old"}
	for _, doc := range []map[string]any{{}, {"episode_id": nil}} {
		goRun.Document = doc
		if diffs := compareObservations(python, goRun); len(diffs) != 0 {
			t.Fatalf("retired Python episode ID generated findings: %+v", diffs)
		}
	}
	for _, value := range []string{"old", "new", ""} {
		goRun.Document = map[string]any{"episode_id": value}
		if diffs := compareObservations(python, goRun); !hasUnexplainedAt(diffs, "/conversation/episode_id") {
			t.Fatalf("Go episode ID %q was excused: %+v", value, diffs)
		}
	}
}
