package memorystore

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
)

func TestMCPHostedMemoryProvenance(t *testing.T) {
	now := time.Date(2026, 12, 21, 0, 0, 0, 0, time.UTC)
	source := sourceRow{raw: productRow{"evidence": []any{productRow{"source_type": "conversation", "source_id": "c", "captured_at": now.Add(-8 * 24 * time.Hour), "capture_confidence": 0.9, "internal": "hidden"}}, "promotion": productRow{"source_attribution": productRow{"subject_attribution": "user"}}}}
	row := productRow{"id": "m", "created_at": now, "updated_at": now}
	q := mcpoauth.ReadQuery{HostedMemory: true, Limit: 100}
	enrichMemory(row, source, q)
	if row["conversation_id"] != "c" || row["source_id"] != "c" || row["is_backfill"] != true || row["evidence"] != nil || row["subject_attribution"] != "user" || row["capture_confidence"] != 0.9 {
		t.Fatalf("%v", row)
	}
	q.IncludeEvidence = true
	enrichMemory(row, source, q)
	evidence, ok := row["evidence"].([]productRow)
	if !ok || len(evidence) != 1 || evidence[0]["internal"] != nil {
		t.Fatal("evidence projection")
	}
	q.Fields = []string{"source_type"}
	page, err := (MCPCursors{}).present("owner", memoryPage{rows: []productRow{row}}, q, memoryResume{})
	if err != nil {
		t.Fatal(err)
	}
	rows, ok := page["memories"].([]productRow)
	if !ok || len(rows) != 1 || len(rows[0]) != 2 || rows[0]["id"] != "m" || rows[0]["source_type"] != "conversation" || row["updated_at"] != now {
		t.Fatalf("%v", page)
	}
}
