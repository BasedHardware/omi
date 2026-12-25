// Exercise correction limits and linked targets through the review store.

package userdatawritestore

import (
	"strings"
	"testing"
)

func TestReviewCorrection(t *testing.T) {
	row := doc{"fact_id": "a", "conflict_with": []any{"b"}}
	for _, c := range []doc{{}, {"target_fact_id": "a"}, {"target_fact_id": "b", "arg_changes": doc{"city": doc{"to": "Oakland"}}}} {
		if !validCorrection(row, c) {
			t.Fatal("valid correction rejected")
		}
	}
	many := doc{}
	for i := 0; i < 17; i++ {
		many[string(rune('a'+i))] = true
	}
	s := strings.Repeat("é", 1024)
	for i, c := range []doc{
		{"target_fact_id": "c"}, {"target_fact_id": false}, {"arg_changes": true},
		{"arg_changes": many}, {"arg_changes": doc{"x": s + "a"}},
		{"arg_changes": doc{"x": []any{doc{"to": []any{}}}}},
		{"arg_changes": doc{"x": s, "y": s}},
		{"extra": []any{s, s, s, s, s, s}},
	} {
		if validCorrection(row, c) {
			t.Fatalf("accepted invalid case %d", i)
		}
	}
}

func TestReviewCorrectionLinks(t *testing.T) {
	f := setup(t)
	f.memory(t, "source", doc{"promotion": doc{"route": "review"}, "item_revision": 2, "ledger_commit_id": "c", "content_hash": "h"})
	f.memory(t, "linked", doc{"content": "before"})
	key := "memory_review_queue/r"
	f.seed(t, key, doc{"fact_id": "source", "conflict_with": []any{"linked"}, "authority": "canonical_memory", "status": "pending", "source_item_revision": 2, "source_content_hash": "h", "source_commit_id": "c"})
	f.run(t, resolve, "r", `{"decision":"correct","correction":{"target_fact_id":"other","content":"new"}}`, "", 400)
	if len(f.changes) != 0 || f.read(t, key)["status"] != "pending" {
		t.Fatal("review changed")
	}
	f.run(t, resolve, "r", `{"decision":"correct","correction":{"target_fact_id":"linked","content":"new"}}`, "", 400)
	if len(f.changes) != 0 || f.read(t, key)["status"] != "pending" || f.read(t, items+"/linked")["content"] != "before" {
		t.Fatal("canonical review must only resolve its source")
	}
	f.run(t, resolve, "r", `{"decision":"correct","correction":{"target_fact_id":"source","content":"new"}}`, "", 200)
	if f.read(t, items+"/source")["content"] != "new" {
		t.Fatal("source correction missing")
	}
}
