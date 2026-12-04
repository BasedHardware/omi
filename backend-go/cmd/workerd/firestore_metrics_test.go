package main

import (
	"crypto/rand"
	"os"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

type billingTestGuard struct{}

func (billingTestGuard) Err() error     { return nil }
func (billingTestGuard) Tenant() string { return "metrics-test-owner" }

func TestFirestoreBillingOnWorkerMetricsEndpoint(t *testing.T) {
	endpoint := os.Getenv(docstoretest.HostEnv)
	if endpoint == "" {
		if os.Getenv(docstoretest.RequiredEnv) == "1" {
			t.Fatal("Firestore emulator required")
		}
		t.Skip("Firestore emulator unavailable")
	}
	// Route this client through its explicit dial options as in production.
	t.Setenv(docstoretest.HostEnv, "")
	registry := prometheus.NewRegistry()
	store, openErr := docstore.Open(t.Context(), docstore.Config{
		Project: "demo-" + strings.ToLower(rand.Text()[:16]), Emulator: endpoint, Billing: docstore.NewBillingMetrics(registry),
	})
	if openErr != nil {
		t.Fatal(openErr)
	}
	t.Cleanup(func() {
		if err := store.Close(); err != nil {
			t.Error(err)
		}
	})

	const collection = "conversation_finalization_jobs"
	ctx := docstore.WithCaller(t.Context(), docstore.ClaimFinalization)
	guard := billingTestGuard{}
	for _, id := range []string{"job-one", "job-two"} {
		path, err := docstore.Doc(collection, id)
		if err != nil {
			t.Fatal(err)
		}
		if err := store.Fenced(ctx, guard, guard.Tenant(), func(tx *docstore.Tx) error {
			var row map[string]any
			if _, err := tx.Get(path, &row); err != nil {
				return err
			}
			return tx.Create(path, map[string]any{"status": "queued"})
		}); err != nil {
			t.Fatal(err)
		}
		if err := store.Fenced(ctx, guard, guard.Tenant(), func(tx *docstore.Tx) error {
			var row map[string]any
			_, err := tx.Get(path, &row)
			return err
		}); err != nil {
			t.Fatal(err)
		}
	}

	query := docstore.GroupScan{Collection: collection, Fields: []string{"status"}, Limit: 10}
	rows, err := store.ScanCollection(ctx, query)
	if err != nil || len(rows) != 2 {
		t.Fatalf("expected two query results, got %d, err=%v", len(rows), err)
	}
	query.Filters = []docstore.Filter{{Field: "status", Operator: "==", Value: "missing"}}
	rows, err = store.ScanCollection(ctx, query)
	if err != nil || len(rows) != 0 {
		t.Fatalf("expected empty query, got %d, err=%v", len(rows), err)
	}

	body := scrape(t, metricsHandler(registry))
	for _, want := range []string{
		`omi_firestore_billed_reads_by_caller_total{caller="database.conversation_finalization_jobs:_claim_finalization_job_txn",collection="conversation_finalization_jobs",kind="lookup"} 2`,
		`omi_firestore_billed_reads_by_caller_total{caller="database.conversation_finalization_jobs:_claim_finalization_job_txn",collection="conversation_finalization_jobs",kind="not_found"} 2`,
		`omi_firestore_billed_reads_by_caller_total{caller="database.conversation_finalization_jobs:_claim_finalization_job_txn",collection="conversation_finalization_jobs",kind="query"} 3`,
		`omi_firestore_billed_writes_by_caller_total{caller="database.conversation_finalization_jobs:claim_finalization_job",collection="conversation_finalization_jobs",op="create"} 2`,
	} {
		if !strings.Contains(body, want+"\n") {
			t.Errorf("metrics missing %q\n%s", want, body)
		}
	}
}
