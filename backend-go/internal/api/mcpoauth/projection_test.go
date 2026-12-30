package mcpoauth

import "testing"

func TestHostedListFields(t *testing.T) {
	for _, tool := range []string{"get_memories", "get_daily_summaries"} {
		for _, invalid := range []any{"id", []any{"bad"}, []any{false}} {
			if _, err := ParseRead(Operation{Name: tool, RPC: true, Arguments: object{"fields": invalid}}); err == nil {
				t.Fatalf("%s accepted %v", tool, invalid)
			}
		}
		q, err := ParseRead(Operation{Name: tool, RPC: true, Arguments: object{"fields": []any{"id", "id"}}})
		if err != nil || len(q.Fields) != 1 {
			t.Fatalf("%s: %v %v", tool, q.Fields, err)
		}
	}
	got := Project(object{"date": "2026-12-21", "headline": "day", "overview": "large"}, []string{"headline"}, "date")
	if len(got) != 2 || got["date"] == nil || got["headline"] != "day" {
		t.Fatal(got)
	}
}
