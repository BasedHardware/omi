package docstore

import (
	"slices"
	"strings"
	"testing"
	"time"
)

func TestConversationTombstoneNamesTheMergeThatMadeTheCard(t *testing.T) {
	marker := ConversationTombstone("id", map[string]any{"merge_target_job_id": "job"}, time.Now())
	if marker["merge_target_job_id"] != "job" {
		t.Fatalf("marker %v", marker)
	}
	if _, named := ConversationTombstone("id", map[string]any{}, time.Now())["merge_target_job_id"]; named {
		t.Fatal("a plain recording names no merge")
	}
}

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

func TestConversationMarkerIDs(t *testing.T) {
	for _, tc := range []struct {
		stored any
		want   []string
	}{
		{nil, []string{"doc"}}, {"doc", []string{"doc"}}, {7, []string{"doc"}}, {"", []string{"doc"}},
		{"a/b", []string{"doc"}}, {"..", []string{"doc"}}, {"__x__", []string{"doc"}},
		{strings.Repeat("x", 1501), []string{"doc"}}, {"older", []string{"doc", "older"}},
	} {
		if got := ConversationMarkerIDs("doc", map[string]any{"id": tc.stored}); !slices.Equal(got, tc.want) {
			t.Errorf("%v: %v", tc.stored, got)
		}
	}
}
