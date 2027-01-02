package pythonbatch

import (
	"context"
	"errors"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit/shadow"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type memoryReads struct {
	docs   map[docstore.Ref]docstore.Snapshot
	ledger map[docstore.Ref][]docstore.ScanRow
	marker map[string]any
	err    error
}

func (m memoryReads) Lookup(_ context.Context, refs []docstore.Ref) ([]docstore.Snapshot, error) {
	rows := make([]docstore.Snapshot, 0, len(refs))
	for _, ref := range refs {
		rows = append(rows, m.docs[ref])
	}
	return rows, m.err
}

func (m memoryReads) ScanChildren(_ context.Context, parent docstore.Ref, _ docstore.GroupScan) ([]docstore.ScanRow, error) {
	return m.ledger[parent], m.err
}

func (m memoryReads) ReadDeletionMarker(context.Context, string) (map[string]any, error) {
	return m.marker, m.err
}

func testRef(t *testing.T, collection, id string) docstore.Ref {
	t.Helper()
	ref, err := docstore.Doc(collection, id)
	if err != nil {
		t.Fatal(err)
	}
	return ref
}

func TestJobViewPreservesOptionalFieldsAndFrozenRoute(t *testing.T) {
	t.Parallel()
	src := Source{Namespace: "batch_pipeline_prod", R: memoryReads{docs: map[docstore.Ref]docstore.Snapshot{
		testRef(t, "batch_pipeline_prod_jobs", "provider"): {
			Exists: true, UpdateTime: time.Unix(10, 20), Fields: map[string]any{
				"segment_id": "provider", "owner_id": "u", "state": "vendor_held",
				"capture_at": 1.25, "duration_seconds": int64(45), "attempt": int64(7),
				"policy": map[string]any{"stt_route": "parakeet"}, "stt_route": map[string]any{"stt_route": "provider"},
				"provider_attempts": []any{map[string]any{}, map[string]any{}}, "measured_held_vad_speech_seconds": int64(0),
			},
		},
		testRef(t, "batch_pipeline_prod_jobs", "legacy"): {
			Exists: true, Fields: map[string]any{"segment_id": "legacy", "owner_id": "u", "state": "ready"},
		},
	}}}
	got, err := src.Jobs(t.Context(), queuetest.Admitting(t, "u"), []string{"missing", "provider", "legacy"})
	if err != nil || len(got) != 3 {
		t.Fatalf("read jobs: count=%d, err=%v", len(got), err)
	}
	if row := got[0]; row.SegmentID != "missing" || row.Exists || !row.UpdateTime.IsZero() {
		t.Fatalf("missing row = %+v", row)
	}
	if row := got[1]; row.Route != "provider" || row.VendorAttempts != 2 || row.Attempt != 7 || !row.Held ||
		row.CaptureAt != 1.25 || row.DurationSeconds != 45 || !row.UpdateTime.Equal(time.Unix(10, 20)) ||
		row.HeldSpeechSeconds == nil || *row.HeldSpeechSeconds != 0 {
		t.Fatalf("provider row = %+v", row)
	}
	if row := got[2]; row.HeldSpeechSeconds != nil || row.Route != "" || row.ResultDigest != "" {
		t.Fatalf("legacy row = %+v", row)
	}
}

func TestLedgerRejectsForeignAndNestedRows(t *testing.T) {
	t.Parallel()
	src := Source{Namespace: "batch_pipeline_prod", R: memoryReads{ledger: map[docstore.Ref][]docstore.ScanRow{
		testRef(t, "users", "u"): {{Path: "users/u/sync_content_ledger/ours"}, {Path: "users/other/sync_content_ledger/theirs"}},
	}}}
	rows, err := src.Ledger(t.Context(), queuetest.Admitting(t, "u"), "u", shadow.LedgerCursor{}, 10)
	if rows != nil || !errors.Is(err, errUnreadable) {
		t.Fatalf("foreign row: count=%d, err=%v", len(rows), err)
	}
	rows, err = ledgerRows("users/u/sync_content_ledger/", []docstore.ScanRow{{Path: "users/u/sync_content_ledger/a/nested/b"}})
	if rows != nil || !errors.Is(err, errUnreadable) {
		t.Fatalf("nested row: count=%d, err=%v", len(rows), err)
	}
}

func TestReadsRejectForeignDocumentsAndInvalidCapabilities(t *testing.T) {
	t.Parallel()
	var labels []string
	src := Source{
		Namespace: "batch_pipeline_prod",
		R: memoryReads{docs: map[docstore.Ref]docstore.Snapshot{
			testRef(t, "batch_pipeline_prod_jobs", "seg"): {Exists: true, Fields: map[string]any{"owner_id": "other"}},
		}},
		CountCall: func(label string) { labels = append(labels, label) },
	}
	if _, err := src.Jobs(t.Context(), queue.Admitting{}, []string{"seg"}); !errors.Is(err, queue.ErrState) {
		t.Fatalf("inactive scope: %v", err)
	}
	scope := queuetest.Admitting(t, "u")
	if _, err := src.Ledger(t.Context(), scope, "other", shadow.LedgerCursor{}, 10); !errors.Is(err, docstore.ErrOwnerMismatch) {
		t.Fatalf("foreign ledger: %v", err)
	}
	if _, err := src.Results(t.Context(), scope, make([]string, 101)); !errors.Is(err, docstore.ErrPath) {
		t.Fatalf("oversized lookup: %v", err)
	}
	if len(labels) != 0 {
		t.Fatalf("local refusals attempted reads: %v", labels)
	}
	if rows, err := src.Jobs(t.Context(), scope, []string{"seg"}); rows != nil || !errors.Is(err, docstore.ErrOwnerMismatch) {
		t.Fatalf("foreign job: count=%d, err=%v", len(rows), err)
	}
}

func TestEveryReadAttemptIsMeteredIncludingFailuresAndEmptyResults(t *testing.T) {
	t.Parallel()
	var labels []string
	src := Source{
		Namespace: "batch_pipeline_prod",
		R:         memoryReads{},
		CountCall: func(label string) { labels = append(labels, label) },
	}
	scope := queuetest.Admitting(t, "u")
	if _, err := src.Jobs(t.Context(), scope, []string{"missing"}); err != nil {
		t.Fatal(err)
	}
	if _, err := src.Ledger(t.Context(), scope, "u", shadow.LedgerCursor{}, 10); err != nil {
		t.Fatal(err)
	}
	if _, err := src.Deleting(t.Context(), scope, "u"); err != nil {
		t.Fatal(err)
	}
	readErr := errors.New("read unavailable")
	src.R = memoryReads{err: readErr}
	if _, err := src.Jobs(t.Context(), scope, []string{"missing"}); !errors.Is(err, readErr) {
		t.Fatal(err)
	}
	if _, err := src.Ledger(t.Context(), scope, "u", shadow.LedgerCursor{}, 10); !errors.Is(err, readErr) {
		t.Fatal(err)
	}
	if _, err := src.Deleting(t.Context(), scope, "u"); !errors.Is(err, readErr) {
		t.Fatal(err)
	}
	want := []string{"batchshadowd:lookup", "batchshadowd:scan_children", "batchshadowd:read_deletion_marker"}
	if !slices.Equal(labels, slices.Concat(want, want)) {
		t.Fatalf("metered reads = %v", labels)
	}
}

func TestReadsRejectMalformedNumericEvidence(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct{ table, field string }{
		{"jobs", "attempt"}, {"jobs", "capture_at"}, {"jobs", "duration_seconds"},
		{"jobs", "provider_attempts"}, {"jobs", "measured_held_vad_speech_seconds"},
		{"results", "log_sequence"}, {"results", "committed_at"},
	} {
		t.Run(tc.field, func(t *testing.T) {
			t.Parallel()
			ref := testRef(t, speechNamespace+"_"+tc.table, "segment")
			source := Source{Namespace: speechNamespace, R: memoryReads{docs: map[docstore.Ref]docstore.Snapshot{
				ref: {Exists: true, Fields: map[string]any{"owner_id": "owner", "segment_id": "segment", tc.field: "malformed"}},
			}}}
			a := queuetest.Admitting(t, "owner")
			var err error
			if tc.table == "jobs" {
				_, err = source.Jobs(t.Context(), a, []string{"segment"})
			} else {
				_, err = source.Results(t.Context(), a, []string{"segment"})
			}
			if !errors.Is(err, errUnreadable) {
				t.Fatalf("malformed %s: got %v, want unreadable", tc.field, err)
			}
		})
	}
}
