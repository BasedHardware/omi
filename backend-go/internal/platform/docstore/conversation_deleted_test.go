package docstore

import (
	"fmt"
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

func TestConversationTombstoneNamesWhatWasMerged(t *testing.T) {
	many := make([]any, 600)
	for i := range many {
		many[i] = fmt.Sprint(i)
	}
	merge := func(fields map[string]any) map[string]any {
		return map[string]any{"external_data": map[string]any{"merge_metadata": fields}}
	}
	for name, tc := range map[string]struct {
		row  map[string]any
		want []string
	}{
		"plain":     {map[string]any{}, nil},
		"by hand":   {merge(map[string]any{"source_conversation_ids": []any{"a", "b"}, "earlier_source_ids": []any{"b", "c"}}), []string{"a", "b", "c"}},
		"by sync":   {map[string]any{"sync_merged_from": []any{"donor"}}, []string{"donor"}},
		"malformed": {merge(map[string]any{"source_conversation_ids": "a", "earlier_source_ids": []any{"", 7, nil, "b"}}), []string{"b"}},
	} {
		got, _ := ConversationTombstone("id", tc.row, time.Now())["merged_source_ids"].([]string)
		if !slices.Equal(got, tc.want) {
			t.Errorf("%s: %v, want %v", name, got, tc.want)
		}
	}
	capped := ConversationTombstone("id", map[string]any{"sync_merged_from": many}, time.Now())
	if got, _ := capped["merged_source_ids"].([]string); len(got) != maxMergedSources {
		t.Errorf("kept %d sources", len(got))
	}
}
