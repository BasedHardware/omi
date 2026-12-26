package devtailstore

import (
	"net/http"
	"testing"
)

// Search never returns a recording with the pre-pairing mark.
func TestSearchLeavesAnEarlyRecordingOut(t *testing.T) {
	f := openFixture(t)
	now := f.s.Clock.Now()
	for id, marked := range map[string]bool{"early": true, "later": false} {
		f.seed(t, "conversations/"+id, doc{
			"id": id, "created_at": now, "started_at": now, "finished_at": now, "status": "completed", "discarded": false,
			"pre_pairing_quarantined": marked, "structured": doc{"title": id},
		})
	}
	f.results = Results{Keyword: true, Hits: []Hit{{ID: "early"}, {ID: "later"}}}
	rows, ok := f.request(t, http.MethodGet, conversations+"/search?query=x", "", 200)["conversations"].([]any)
	if !ok || len(rows) != 1 {
		t.Fatal(rows)
	}
	if row, ok := rows[0].(doc); !ok || row["id"] != "later" {
		t.Fatal(rows)
	}
}
