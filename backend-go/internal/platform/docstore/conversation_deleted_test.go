package docstore

import (
	"fmt"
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

func TestConversationTombstoneNamesWhatWasMerged(t *testing.T) {
	many := make([]any, 600)
	for i := range many {
		many[i] = fmt.Sprint(i)
	}
	merge := func(fields map[string]any) map[string]any {
		return map[string]any{"external_data": map[string]any{"merge_metadata": fields}}
	}
	long := strings.Repeat("x", 1500)
	for name, tc := range map[string]struct {
		row  map[string]any
		want []string
	}{
		"plain":   {map[string]any{}, nil},
		"by hand": {merge(map[string]any{"source_conversation_ids": []any{"a", "b"}, "earlier_source_ids": []any{"b", "c"}}), []string{"a", "b", "c"}},
		"by sync": {map[string]any{"sync_merged_from": []any{"donor"}}, []string{"donor"}},
		"both ways": {
			map[string]any{"external_data": merge(map[string]any{"source_conversation_ids": []any{"a", "b", long}})["external_data"], "sync_merged_from": []any{"donor"}},
			[]string{"a", "b", long, "donor"},
		},
		"malformed": {merge(map[string]any{"source_conversation_ids": "a", "earlier_source_ids": []any{"", 7, nil, "b"}}), []string{"b"}},
	} {
		marker := ConversationTombstone("id", tc.row, time.Now())
		if got, ok := marker["merged_source_ids"].([]string); ok != (tc.want != nil) || !slices.Equal(got, tc.want) {
			t.Errorf("%s: %v, want %v", name, got, tc.want)
		}
		if marker["external_data"] != nil {
			t.Errorf("%s: the marker keeps more than ids", name)
		}
	}
	for _, listed := range []int{maxMergedSources, len(many)} {
		marker := ConversationTombstone("id", map[string]any{"sync_merged_from": many[:listed]}, time.Now())
		if got, ok := marker["merged_source_ids"].([]string); !ok || len(got) != maxMergedSources {
			t.Errorf("kept %d of %d sources", len(got), listed)
		}
	}
}
