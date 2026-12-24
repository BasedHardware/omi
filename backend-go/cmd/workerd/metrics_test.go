package main

import (
	"context"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func testKind() queue.Kind {
	return queue.Kind{Name: "example", Formats: []int{1}, Steps: []string{"call"}, Causes: []queue.Cause{"declared"}}
}

func TestQueueObserverUsesOnlyDeclaredLabels(t *testing.T) {
	t.Parallel()
	registry := prometheus.NewRegistry()
	m := newQueueMetrics(registry, []queue.Kind{testKind()}, gateAbandoned)
	m.Outcome("example", queue.TerminalSuccess, queue.CauseNone)
	m.Outcome("private-kind", "private-result", "private-cause")
	m.Retry("example", "declared")
	m.Yield("private-kind", "private-cause")
	m.BudgetRequeue(gateAbandoned)
	m.Step("example", "call", 250*time.Millisecond)
	m.Step("example", "private-step", 500*time.Millisecond)

	body := scrape(t, metricsHandler(registry))
	if strings.Contains(body, "private-") {
		t.Fatal("metrics leaked an undeclared label")
	}
	for _, want := range []string{
		`omi_queue_outcomes_total{cause="none",kind="example",outcome="success"} 1`,
		`omi_queue_outcomes_total{cause="unknown",kind="unknown",outcome="unknown"} 1`,
		`omi_queue_retries_total{cause="declared",kind="example"} 1`,
		`omi_queue_yields_total{cause="unknown",kind="unknown"} 1`,
		`omi_queue_budget_requeues_total{cause="gate_abandoned"} 1`,
		`omi_queue_step_duration_seconds_sum{kind="example",step="call"} 0.25`,
		`omi_queue_step_duration_seconds_count{kind="example",step="unknown"} 1`,
	} {
		if !strings.Contains(body, want) {
			t.Errorf("metrics missing %q", want)
		}
	}
}

func TestMetricsScrapeCountsJobsWithNoHandler(t *testing.T) {
	t.Parallel()
	h := queuetest.Open(t, queuetest.Policy(), testKind())
	workers := h.Start(nil)
	registry := prometheus.NewRegistry()
	registry.MustRegister(newStrandedCollector(workers))
	mux := metricsHandler(registry)
	assertStatus(t, mux, http.MethodGet, "/health", http.StatusNotFound)
	assertStatus(t, mux, http.MethodGet, "/ready", http.StatusNotFound)
	assertGauge(t, mux, "0")

	_, err := h.Store.Enqueue(t.Context(), queue.NewJob{
		Key: "queued-job", Tenant: "test-tenant", Kind: "example", Format: 1,
		Step: "call", Meta: []byte(`{}`), RunAt: time.Now().Add(-time.Minute),
	})
	if err != nil {
		t.Fatal(err)
	}
	assertGauge(t, mux, "1")

	workers.Stop()
	h.Store.Close()
	// With nothing else registered, a failed query leaves no metric to serve.
	assertStatus(t, mux, http.MethodGet, "/metrics", http.StatusInternalServerError)
}

func TestMetricsScrapeServesCustodyCountersWhenDatabaseTimesOut(t *testing.T) {
	t.Parallel()
	registry := prometheus.NewRegistry()
	custody := prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_go_batch_custody_failures_total",
		Help: "External Go Batch custody failures observed by workerd."}, []string{"reason"})
	custody.WithLabelValues("epoch_sealed").Inc()
	stranded := strandedCollector{
		count:  prometheus.NewDesc("omi_queue_stranded_jobs", "Due jobs this replica cannot claim.", nil, nil),
		oldest: prometheus.NewDesc("omi_queue_stranded_oldest_due_seconds", "Oldest stranded job age.", nil, nil),
		read: func(ctx context.Context) (int64, float64, error) {
			<-ctx.Done() // the database never answers within the probe deadline
			return 0, 0, ctx.Err()
		},
	}
	registry.MustRegister(custody, stranded, newCustodyCollector(nil, nil, nil))
	body := scrape(t, metricsHandler(registry))
	if !strings.Contains(body, `omi_go_batch_custody_failures_total{reason="epoch_sealed"} 1`) {
		t.Fatalf("custody counter missing after a database timeout:\n%s", body)
	}
	for _, absent := range []string{"omi_queue_stranded_jobs ", "omi_go_batch_paid_unprocessed_owners_over_24h "} {
		if strings.Contains(body, absent) {
			t.Fatalf("served %q without a successful read", absent)
		}
	}
}

func TestCustomerWaitCollectorServesLastBackgroundPass(t *testing.T) {
	t.Parallel()
	registry := prometheus.NewRegistry()
	collector := newCustomerWaitCollector(nil)
	registry.MustRegister(collector)
	body := scrape(t, metricsHandler(registry))
	for _, absent := range []string{
		"omi_queue_waiting_on_customer_owners ",
		"omi_queue_waiting_on_customer_units ",
		"omi_queue_waiting_on_customer_audio_seconds ",
		"omi_queue_expired_unfunded_total ",
	} {
		if strings.Contains(body, absent) {
			t.Fatalf("served %q before a successful pass", absent)
		}
	}
	collector.last.Store(&queue.CustomerWait{Owners: 2, Units: 3, AudioSeconds: 12.5, ExpiredUnfunded: 4})
	body = scrape(t, metricsHandler(registry))
	for _, want := range []string{
		"omi_queue_waiting_on_customer_owners 2",
		"omi_queue_waiting_on_customer_units 3",
		"omi_queue_waiting_on_customer_audio_seconds 12.5",
		"omi_queue_expired_unfunded_total 4",
	} {
		if !strings.Contains(body, want) {
			t.Errorf("metrics missing %q", want)
		}
	}
}

func TestCustomerWaitCollectorRefreshReadsCurrentCounts(t *testing.T) {
	t.Parallel()
	h := queuetest.Open(t, queuetest.Policy(), testKind())
	ctx := t.Context()
	conn, err := pgx.Connect(ctx, h.URL)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if closeErr := conn.Close(context.Background()); closeErr != nil {
			t.Errorf("close counts connection: %v", closeErr)
		}
	}()
	collector := newCustomerWaitCollector(h.Store)
	registry := prometheus.NewRegistry()
	registry.MustRegister(collector)
	for _, want := range []int{7, 9} {
		if _, err := conn.Exec(ctx, "UPDATE queue_settings SET expired_unfunded=$1", want); err != nil {
			t.Fatal(err)
		}
		if err := collector.refresh(ctx); err != nil {
			t.Fatal(err)
		}
		body := scrape(t, metricsHandler(registry))
		line := fmt.Sprintf("omi_queue_expired_unfunded_total %d", want)
		if !strings.Contains(body, line) {
			t.Fatalf("scrape missing %q:\n%s", line, body)
		}
	}
}

func assertGauge(t *testing.T, handler http.Handler, want string) {
	t.Helper()
	body := scrape(t, handler)
	if !strings.Contains(body, "# TYPE omi_queue_stranded_jobs gauge\n") ||
		!strings.Contains(body, "omi_queue_stranded_jobs "+want+"\n") ||
		!strings.Contains(body, "# TYPE omi_queue_stranded_oldest_due_seconds gauge\n") {
		t.Fatalf("expected stranded gauge of %s, got %s", want, body)
	}
}

func scrape(t *testing.T, handler http.Handler) string {
	t.Helper()
	response := httptest.NewRecorder()
	handler.ServeHTTP(response, httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/metrics", nil))
	if response.Code != http.StatusOK {
		t.Fatalf("scrape status = %d", response.Code)
	}
	return response.Body.String()
}
