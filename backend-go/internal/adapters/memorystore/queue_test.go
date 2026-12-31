package memorystore

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestQueueRepairsOnce(t *testing.T) {
	bench := docstoretest.Open(t)
	const uid = "uid-review-queue"
	ctx := t.Context()
	collection := bench.Raw.Collection("users/" + uid + "/memory_review_queue")
	stale := canonicalRow()
	stale["status"] = "pending"
	for id, row := range map[string]map[string]any{
		"stale":   stale,
		"legacy":  {"status": "pending", "candidate": map[string]any{"content": "visible"}},
		"removed": {"status": "pending", "metadata": `{"content_blocks":[{"type":"itemLink","kind":"conversation","id":"gone"}]}`},
	} {
		if _, err := collection.Doc(id).Set(ctx, row); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := bench.Raw.Doc("users/"+uid+"/deleted_conversations/gone").Set(ctx, map[string]any{"deleted": true}); err != nil {
		t.Fatal(err)
	}
	now := time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)
	var versions []time.Time
	for i := range 2 {
		q := Queue{Store: New(bench.Store), Clock: clock.Fixed{T: now.Add(time.Duration(i) * time.Hour)}}
		rows, err := q.ListReviews(ctx, apitest.CallForTest(t, uid), memories.ReviewQuery{Status: "pending", Limit: 10})
		if err != nil || len(rows) != 1 || rows[0]["review_id"] != "legacy" {
			t.Fatalf("pass %d: rows=%v err=%v", i, rows, err)
		}
		for j, id := range []string{"legacy", "stale", "removed"} {
			snap, err := collection.Doc(id).Get(ctx)
			if err != nil {
				t.Fatal(err)
			}
			if i == 0 {
				versions = append(versions, snap.UpdateTime)
			} else if !snap.UpdateTime.Equal(versions[j]) {
				t.Errorf("second GET rewrote %s", id)
			}
			if id == "stale" && snap.Data()["status"] != "tombstoned" {
				t.Error("stale review still pending")
			}
		}
	}
}
