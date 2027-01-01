package graphrefs

import (
	"errors"
	"fmt"
	"testing"
)

func TestSupportBudgetAndReadFailure(t *testing.T) {
	calls, limit := 0, 300
	docs := map[string]document{}
	get := func(keys ...string) (document, error) {
		if calls == limit {
			return nil, ErrBudget
		}
		calls++
		return docs[keys[0]], nil
	}
	ids := make([]any, 100)
	for i := range ids {
		ids[i] = "m"
	}
	row := map[string]any{"memory_ids": ids}
	if live, err := Supported(get, row); live || err != nil || calls != 3 {
		t.Fatalf("live=%t err=%v calls=%d", live, err, calls)
	}
	calls = 0
	for i := range ids {
		ids[i] = fmt.Sprintf("m%d", i)
	}
	limit = 60
	if live, err := Supported(get, row); live || !errors.Is(err, ErrBudget) || calls != 60 {
		t.Fatalf("live=%t err=%v calls=%d", live, err, calls)
	}
	calls, limit = 0, 300
	if live, err := Supported(get, row); live || err != nil || calls != 300 {
		t.Fatalf("live=%t err=%v calls=%d", live, err, calls)
	}
	calls = 0
	oversized := map[string]any{"memory_ids": append(ids, "extra")}
	if _, err := Supported(get, oversized); err != nil || calls > 300 {
		t.Fatalf("err=%v calls=%d", err, calls)
	}
	failure := errors.New("read failed")
	failed := func(...string) (map[string]any, error) { return nil, failure }
	if live, err := Supported(failed, row); live || !errors.Is(err, failure) {
		t.Fatalf("live=%t err=%v", live, err)
	}
}

func TestHistoricalDeleteMarkers(t *testing.T) {
	for _, row := range []map[string]any{{"deleted": true}, {"source_state": "purged"}, {"status": "tombstoned"}} {
		docs := map[string]map[string]any{"memories": row}
		get := func(keys ...string) (map[string]any, error) { return docs[keys[0]], nil }
		if live, err := LiveMemory(get, "m", true); live || err != nil {
			t.Fatalf("live=%t err=%v", live, err)
		}
	}
}

func TestLockedConversationCannotSupportOrganization(t *testing.T) {
	docs := map[string]document{"conversations": {"id": "c", "is_locked": true}}
	get := func(parts ...string) (document, error) { return docs[parts[0]], nil }
	if live, err := Supported(get, map[string]any{"conversation_ids": []any{"c"}}); live || err != nil {
		t.Fatalf("live=%t err=%v", live, err)
	}
}

func TestCorrectionAndLateCitation(t *testing.T) {
	docs := map[string]map[string]any{"old": {"status": "superseded", "superseded_by": "new"}, "new": {"status": "active", "source_state": "active"}}
	get := func(parts ...string) (map[string]any, error) {
		var row document
		if parts[0] == "memory_items" {
			row = docs[parts[1]]
		}
		return row, nil
	}
	ids := []any{}
	for i := range 20 {
		ids = append(ids, string(rune('a'+i)))
	}
	row := map[string]any{"memory_ids": append(ids, "old")}
	for _, status := range []string{"active", "tombstoned", "superseded"} {
		docs["new"]["status"] = status
		if live, err := Supported(get, row); live != (status != "tombstoned") || err != nil {
			t.Fatalf("status=%s live=%t err=%v", status, live, err)
		}
	}
}
