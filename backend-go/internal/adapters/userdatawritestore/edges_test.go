package userdatawritestore

import (
	"strings"
	"testing"
	"time"
)

func TestPagedClear(t *testing.T) {
	f := setup(t)
	body := `{"memories":[` + strings.Repeat(`{"content":"row"},`, 99) + `{"content":"row"}]}`
	for range 5 {
		f.run(t, "POST /v3/memories/batch", "", body, "", 200)
	}
	f.run(t, clearAll, "", "", "", 200)
	if len(f.changes) != 7 || len(f.changes[5].IDs) != 499 || len(f.changes[6].IDs) != 1 {
		t.Fatal("missing page")
	}
	for _, page := range f.changes[5:] {
		d := f.read(t, items+"/"+page.IDs[0])
		if d["content"] != nil || d["status"] != "tombstoned" {
			t.Fatal(d)
		}
	}
}

func TestClosedHistory(t *testing.T) {
	f := setup(t)
	f.memory(t, "closed", doc{"kind": "fact", "ledger_schema_version": ledger, "intent_backed": true, "source_state": "active", "processing_state": "processed", "content": "prior", "visibility": "private", "sensitivity_labels": []string{}})
	key := items + "/closed"
	d := f.read(t, key)
	d["status"], d["valid_to"] = "superseded", time.Unix(100, 0)
	f.seed(t, key, d)
	op := `{"operation_id":"00000000-0000-4000-8000-000000000001"}`
	for range 2 {
		f.run(t, revert, "closed", op, "", 200)
	}
	if len(f.changes) != 1 {
		t.Fatal("replayed append")
	}
	d["superseded_by"] = "closed"
	f.seed(t, key, d)
	f.run(t, revert, "closed", op, "", 409)
}
