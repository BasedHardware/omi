package memorystore

import (
	"errors"
	"fmt"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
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
		"legacy":  {"status": "pending", "source_conversation_id": "live", "candidate": map[string]any{"content": "visible"}},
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

func TestReviewRepairBatches(t *testing.T) {
	for _, n := range []int{501, 600} {
		w := reviewWalk{repairs: make([]repair, n), clear: true, next: "cursor"}
		for i := range w.repairs {
			w.repairs[i].id = fmt.Sprint(i)
		}
		seen := 0
		for batch := range reviewBatches(w) {
			writes := len(batch.repairs)
			for _, r := range batch.repairs {
				if r.id != fmt.Sprint(seen) {
					t.Fatal("repair skipped or repeated")
				}
				seen++
			}
			if batch.clear || batch.next != "" {
				writes++
				if seen != n || batch.next != "cursor" {
					t.Fatal("premature cursor")
				}
				seen++
			}
			if writes > 200 {
				t.Fatalf("%d writes", writes)
			}
		}
		if seen != n+1 {
			t.Fatal("missing repairs or cursor")
		}
	}
}

type markerSpy struct {
	probes, groups     int
	empty              bool
	probeErr, groupErr error
}

func (m *markerSpy) ScanChildren(_ []string, s docstore.GroupScan) ([]docstore.ScanRow, error) {
	if s.Collection != "deleted_conversations" || s.Limit != 1 {
		return nil, errors.New("unbounded probe")
	}
	m.probes++
	if m.empty || m.probeErr != nil {
		return nil, m.probeErr
	}
	return []docstore.ScanRow{{}}, nil
}

func (m *markerSpy) GetMasked(_ string, ids, _ []string) ([]docstore.Snapshot, error) {
	m.groups++
	rows := make([]docstore.Snapshot, len(ids))
	for i, id := range ids {
		rows[i].Exists = id == "42"
	}
	return rows, m.groupErr
}

func TestReviewMarkerReads(t *testing.T) {
	ids := make([]string, 100)
	for i := range ids {
		ids[i] = fmt.Sprint(i)
	}
	w := reviewWalk{markerReadsLeft: 102}
	spy := markerSpy{empty: true}
	removed, err := w.deletedLinks(&spy, slices.Clone(ids))
	if err != nil || len(removed) != 0 || spy.probes != 1 || spy.groups != 0 {
		t.Fatalf("empty: %+v %v", spy, err)
	}
	spy.empty = false
	removed, err = w.deletedLinks(&spy, append(slices.Clone(ids), "42", "bad/id"))
	if err != nil || len(removed) != 1 || !removed["42"] || spy.probes != 2 || spy.groups != 1 {
		t.Fatalf("grouped: %+v %v", spy, err)
	}
	if _, err = w.deletedLinks(&spy, ids); !errors.Is(err, docstore.ErrDeletionsUnread) || spy.probes != 2 {
		t.Fatal("budget exceeded")
	}
	for _, broken := range []*markerSpy{{probeErr: errors.New("probe")}, {groupErr: errors.New("group")}} {
		w.markerReadsLeft = 102
		if set, e := w.deletedLinks(broken, ids); set != nil || !errors.Is(e, docstore.ErrDeletionsUnread) {
			t.Fatal("marker read failed open")
		}
	}
}
