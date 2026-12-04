package main

import (
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestMeteredReaderCountsEmptyAndFailedCallsAndBlocksTheNextRead(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	bench := docstoretest.Open(t)
	pool := testPool(t)
	if _, err := pool.Exec(ctx, migrateBudgetSQL); err != nil {
		t.Fatal(err)
	}
	m := newMetrics()
	project := strings.SplitN(bench.Raw.Collection("users").Path, "/", 3)[1]
	reader, err := docstore.OpenReader(ctx, docstore.Config{Project: project, Emulator: os.Getenv(docstoretest.HostEnv)},
		docstore.WithReadCounter(func(op string) { m.firestoreCall("batchshadowd:" + op) }))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := reader.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	metered := meteredReader{reader: reader, budget: &readBudget{pool: pool, clock: clock.System{}, hour: 10, day: 2, metrics: m}}
	parent, err := docstore.Doc("users", "uid")
	if err != nil {
		t.Fatal(err)
	}
	rows, err := metered.ScanChildren(ctx, parent, docstore.GroupScan{Collection: "ledger", Fields: []string{"state"}, Limit: 2})
	if err != nil || len(rows) != 0 {
		t.Fatalf("expected one charged empty query, got %d rows: %v", len(rows), err)
	}
	if _, err := metered.Lookup(ctx, []docstore.Ref{{}}); err == nil || errors.Is(err, errReadBudget) {
		t.Fatalf("expected one charged invalid lookup: %v", err)
	}
	if _, err := metered.ReadDeletionMarker(ctx, "uid"); !errors.Is(err, errReadBudget) {
		t.Fatalf("daily cap did not stop marker read: %v", err)
	}
	w := httptest.NewRecorder()
	m.handler().ServeHTTP(w, httptest.NewRequestWithContext(ctx, http.MethodGet, "/metrics", nil))
	for _, line := range []string{
		`omi_batch_shadow_external_calls_total{kind="firestore_read"} 2`,
		`omi_batch_shadow_firestore_calls_total{caller="batchshadowd:scan_children"} 1`,
		`omi_batch_shadow_firestore_calls_total{caller="batchshadowd:lookup"} 1`,
		`omi_batch_shadow_firestore_budget_reads_total 2`,
		`omi_batch_shadow_budget_stopped_total 1`,
	} {
		if !strings.Contains(w.Body.String(), line+"\n") {
			t.Errorf("missing sample %q", line)
		}
	}
}
