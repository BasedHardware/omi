package shadow

import (
	"errors"
	"fmt"
	"testing"
	"time"
)

func TestIngestPagesAcrossTiedLedgerTimestamps(t *testing.T) {
	t.Parallel()
	svc, mem, now := openTestService(t)
	mem.rows = []LedgerRow{rowAt(now, "a"), rowAt(now, "b"), rowAt(now, "c")}
	for i, id := range []string{"a", "b", "c"} {
		mem.rows[i].ContentKey = "upload-" + id
		mem.jobs[id] = validJob(id)
	}
	if pass, err := svc.IngestPass(t.Context()); err != nil || pass.Admitted != 2 || !mem.cursors["owner"].IsZero() {
		t.Fatalf("partial timestamp = %+v, %v, cursor %v", pass, err, mem.cursors["owner"])
	}
	if pass, err := svc.IngestPass(t.Context()); err != nil || pass.Admitted != 1 || pass.Replayed != 0 || !mem.cursors["owner"].Equal(now) {
		t.Fatalf("complete timestamp = %+v, %v, cursor %v", pass, err, mem.cursors["owner"])
	}
}

func TestFullPagesOfOneTimestampAdvanceWithoutSkippingOrRepeating(t *testing.T) {
	t.Parallel()
	svc, mem, now := openTestService(t)
	const tied, maxPage = 1203, 500
	seconds := 2.0
	for i := range tied + 1 {
		row := rowAt(now.Add(-time.Minute))
		row.ContentKey = fmt.Sprintf("upload-%04d", i)
		if i == tied {
			row.CreatedAt = now
		}
		row.UsageCommittedSeconds = &seconds
		mem.rows = append(mem.rows, row)
	}
	// Only the last row of the tie and the row after it admit a unit.
	for i, id := range map[int]string{tied - 1: "last-tied", tied: "later"} {
		mem.rows[i].SegmentIDs = []string{id}
		mem.jobs[id] = validJob(id)
	}
	svc.owners = map[string]*ownerProgress{"owner": {ingest: ledgerProgress{limit: maxPage}, usage: ledgerProgress{limit: maxPage}}}
	admitted := 0
	for pass, wantCursor := range []time.Time{{}, {}, now} {
		got, err := svc.Poll(t.Context())
		if err != nil {
			t.Fatalf("pass %d: %v", pass, err)
		}
		if got.Replayed != 0 {
			t.Fatalf("pass %d repeated %d rows", pass, got.Replayed)
		}
		admitted += got.Admitted
		if !mem.cursors["owner"].Equal(wantCursor) {
			t.Fatalf("pass %d stored cursor %v, want %v: an unfinished timestamp must not move it", pass, mem.cursors["owner"], wantCursor)
		}
		if want := min((pass+1)*maxPage, tied+1); len(mem.usage) != want {
			t.Fatalf("pass %d recorded usage of %d rows, want %d", pass, len(mem.usage), want)
		}
	}
	if admitted != 2 {
		t.Fatalf("admitted %d units, want the last tied row and the one after it", admitted)
	}
}

func TestIngestRetriesTheWholeTimestampGroupAfterFailure(t *testing.T) {
	t.Parallel()
	svc, mem, now := openTestService(t)
	mem.rows = []LedgerRow{rowAt(now, "a"), rowAt(now, "b"), rowAt(now, "c"), rowAt(now.Add(time.Second), "later")}
	for _, id := range []string{"a", "b", "c", "later"} {
		mem.jobs[id] = validJob(id)
	}
	svc.owners = map[string]*ownerProgress{"owner": {ingest: ledgerProgress{limit: 4}}}
	for i, key := range []string{"upload-a", "upload-b", "upload-c", "upload-later"} {
		mem.rows[i].ContentKey = key
	}
	mem.sinkError, mem.failContent = errors.New("record interrupted"), mem.rows[1].ContentKey
	if _, err := svc.IngestPass(t.Context()); !errors.Is(err, mem.sinkError) || !mem.cursors["owner"].IsZero() {
		t.Fatalf("partial timestamp: err=%v, cursor=%v", err, mem.cursors["owner"])
	}
	mem.sinkError = nil
	if _, err := svc.IngestPass(t.Context()); err != nil || mem.admissions["owner"]["b"] == "" || mem.admissions["owner"]["c"] == "" {
		t.Fatalf("retry missed rows from the interrupted timestamp: %v", err)
	}
}

func TestObserveRetriesTheWholeTimestampGroupAfterFailure(t *testing.T) {
	t.Parallel()
	svc, mem, now := openTestService(t)
	mem.rows = []LedgerRow{rowAt(now), rowAt(now), rowAt(now.Add(time.Second))}
	seconds := 3.0
	for i := range mem.rows {
		mem.rows[i].ContentKey = fmt.Sprintf("upload-%d", i)
		mem.rows[i].UsageCommittedSeconds = &seconds
	}
	svc.owners = map[string]*ownerProgress{"owner": {usage: ledgerProgress{limit: 3}}}
	mem.sinkError, mem.failContent = errors.New("record interrupted"), mem.rows[1].ContentKey
	if _, err := svc.ObservePass(t.Context()); !errors.Is(err, mem.sinkError) {
		t.Fatalf("partial timestamp: %v", err)
	}
	mem.sinkError = nil
	if _, err := svc.ObservePass(t.Context()); err != nil || mem.usage[mem.rows[1].ContentKey] != seconds {
		t.Fatalf("retry missed usage from the interrupted timestamp: %v", err)
	}
}
