package docstore

import (
	"slices"
	"testing"
	"time"
)

func TestConversationTombstoneMarksMergedSources(t *testing.T) {
	for _, tc := range []struct {
		name string
		row  map[string]any
		want bool
	}{
		{"plain", map[string]any{"external_data": map[string]any{"recording_session_id": "r"}}, false},
		{"no external data", map[string]any{}, false},
		{"absorbed donor", map[string]any{"sync_merged_from": []any{"donor"}}, true},
		{"manual merge", map[string]any{"external_data": map[string]any{"merge_metadata": map[string]any{"source_conversation_ids": []any{"a", "b"}}}}, true},
	} {
		marker := ConversationTombstone("id", tc.row, time.Now())
		if got := marker["has_merged_sources"] == true; got != tc.want || marker["external_data"] != nil {
			t.Fatalf("%s: marker %v", tc.name, marker)
		}
	}
}

func TestConversationTombstoneNamesWhoCanStillNeedTheAudio(t *testing.T) {
	claim := func(id string) any { return map[string]any{"conversation_id": id} }
	marker := ConversationTombstone("id", map[string]any{
		"sync_merged_into": "joined", "claims": []any{claim("card-b"), claim("card-a"), claim("card-b"), "odd"},
	}, time.Now())
	cards, ok := marker["claimed_by"].([]string)
	if marker["merged_into"] != "joined" || !ok || !slices.Equal(cards, []string{"", "card-a", "card-b"}) {
		t.Fatalf("marker %v", marker)
	}
	moved := ConversationTombstone("id", map[string]any{"transcript_corrections_moved_to": "manual"}, time.Now())
	if moved["merged_into"] != "manual" {
		t.Fatalf("marker %v", moved)
	}
	odd := ConversationTombstone("id", map[string]any{"sync_merged_into": 7}, time.Now())
	if odd["merged_into"] != 7 { // Unreadable, but not "nothing took it in".
		t.Fatalf("marker %v", odd)
	}
	plain := ConversationTombstone("id", map[string]any{"id": "id"}, time.Now())
	if merged, said := plain["merged_into"]; !said || merged != nil || plain["claimed_by"] != nil {
		t.Fatalf("marker %v", plain)
	}
	if _, said := ConversationTombstone("id", map[string]any{}, time.Now())["merged_into"]; said {
		t.Fatal("a tombstone without a row says that nothing took the conversation in")
	}
}
