package main

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
)

func TestReadBudgetSurvivesRestartAndResetsAtUTCMidnight(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	pool := testPool(t)
	if _, err := pool.Exec(ctx, migrateBudgetSQL); err != nil {
		t.Fatal(err)
	}
	at := time.Date(2026, time.January, 1, 23, 58, 0, 0, time.UTC)
	budget := readBudget{pool: pool, clock: clock.Fixed{T: at.Add(-2 * time.Hour)}, hour: 5, day: 7, metrics: newMetrics()}
	if _, err := budget.reserve(ctx, 2); err != nil {
		t.Fatal(err)
	}
	budget.clock = clock.Fixed{T: at}
	minute, err := budget.reserve(ctx, 5)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := budget.reserve(ctx, 1); !errors.Is(err, errReadBudget) {
		t.Fatalf("hourly cap: %v", err)
	}
	if err := budget.refund(ctx, minute, 1); err != nil {
		t.Fatal(err)
	}
	if _, err := budget.reserve(ctx, 1); err != nil {
		t.Fatalf("unused reservation was not refunded: %v", err)
	}

	// A replacement leader sees both charges and cannot reset either cap.
	replacement := readBudget{pool: pool, clock: clock.Fixed{T: at}, hour: 9, day: 7, metrics: newMetrics()}
	if err := replacement.available(ctx); !errors.Is(err, errReadBudget) {
		t.Fatalf("daily cap at restart: %v", err)
	}
	replacement.clock = clock.Fixed{T: at.Add(2 * time.Minute)}
	if _, err := replacement.reserve(ctx, 1); err != nil {
		t.Fatalf("new UTC day still blocked: %v", err)
	}
	replacement.hour = 6
	if err := replacement.available(ctx); !errors.Is(err, errReadBudget) {
		t.Fatalf("rolling hour must span midnight: %v", err)
	}
}

func TestAdvisoryLeadershipIsExclusiveAndReleasedWithTheSession(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	pool := testPool(t)
	first, err := acquireLeader(ctx, pool)
	if err != nil {
		t.Fatal(err)
	}
	second, err := acquireLeader(ctx, pool)
	if err == nil {
		t.Error("two leaders acquired the same lock")
		if closeErr := closeLeader(ctx, second); closeErr != nil {
			t.Error(closeErr)
		}
	}
	if err != nil && !errors.Is(err, errLeadershipUnavailable) {
		t.Errorf("second leader did not report contention: %v", err)
	}
	if closeErr := closeLeader(ctx, first); closeErr != nil {
		t.Fatal(closeErr)
	}
	// Closing the client starts server-side session cleanup. Under load the
	// backend can still be releasing its locks when the next connection arrives.
	retry, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	tick := time.NewTicker(25 * time.Millisecond)
	defer tick.Stop()
	for {
		second, err = acquireLeader(retry, pool)
		if err == nil {
			break
		}
		if !errors.Is(err, errLeadershipUnavailable) {
			t.Fatal(err)
		}
		select {
		case <-retry.Done():
			t.Fatal("leader lock remained held after closing the session")
		case <-tick.C:
		}
	}
	if err := closeLeader(ctx, second); err != nil {
		t.Fatal(err)
	}
}

func TestLeaderWatchFailsAfterPostgresTerminatesTheSession(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	pool := testPool(t)
	leader, err := acquireLeader(ctx, pool)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if err := closeLeader(ctx, leader); err != nil {
			t.Error(err)
		}
	}()
	var terminated bool
	if err := pool.QueryRow(ctx, "SELECT pg_terminate_backend($1)", leader.PgConn().PID()).Scan(&terminated); err != nil || !terminated {
		t.Fatalf("terminate leader session: %v", err)
	}
	probe, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	held, lost := context.WithCancel(t.Context())
	defer lost()
	if err := watchLeader(probe, leader, lost, newMetrics()); !errors.Is(err, errLeadershipLost) || held.Err() == nil {
		t.Fatalf("terminated leader: got %v, want leadership loss", err)
	}
}

func testPool(t *testing.T) *pgxpool.Pool {
	t.Helper()
	pool, err := pgxpool.New(t.Context(), pgtest.New(t))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	return pool
}

func TestHealthAndReadinessHaveDistinctSemantics(t *testing.T) {
	t.Parallel()
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	check := func(path string, ready bool, want int) {
		t.Helper()
		handler := healthHandler(ctx.Done(), func(context.Context) error {
			if ready {
				return nil
			}
			return errors.New("store unavailable")
		})
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, httptest.NewRequestWithContext(ctx, http.MethodGet, path, nil))
		if w.Code != want {
			t.Errorf("%s: got %d, want %d", path, w.Code, want)
		}
	}
	check("/health", false, http.StatusOK)
	check("/ready", false, http.StatusServiceUnavailable)
	check("/ready", true, http.StatusOK)
	cancel()
	check("/ready", true, http.StatusServiceUnavailable)
}

func TestReadinessWaitsForWorkersToStart(t *testing.T) {
	t.Parallel()
	started := make(chan struct{})
	handler := healthHandler(t.Context().Done(), readyAfter(started, func(context.Context) error { return nil }))
	req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/ready", nil)
	before := httptest.NewRecorder()
	handler.ServeHTTP(before, req)
	if before.Code != http.StatusServiceUnavailable {
		t.Fatalf("ready before workers start: %d", before.Code)
	}
	close(started)
	after := httptest.NewRecorder()
	handler.ServeHTTP(after, req)
	if after.Code != http.StatusOK {
		t.Fatalf("not ready after workers start: %d", after.Code)
	}
}

func TestMetricsExposeOnlyShadowDestinationsAndReaderCallers(t *testing.T) {
	t.Parallel()
	m := newMetrics()
	m.firestoreCall("batchshadowd:lookup")
	m.postgresCall()
	families, err := m.registry.Gather()
	if err != nil {
		t.Fatal(err)
	}
	want := map[string]bool{
		"omi_batch_shadow_external_calls_total":         true,
		"omi_batch_shadow_firestore_calls_total":        true,
		"omi_batch_shadow_firestore_budget_reads_total": true,
		"omi_batch_shadow_budget_stopped_total":         true,
	}
	for _, family := range families {
		name := family.GetName()
		if !want[name] {
			t.Errorf("unexpected metric family %q", name)
		}
		delete(want, name)
		switch name {
		case "omi_batch_shadow_external_calls_total":
			if len(family.GetMetric()) != 2 {
				t.Fatal("external calls must have exactly two allowed destinations")
			}
			for _, sample := range family.GetMetric() {
				label := sample.GetLabel()[0].GetValue()
				if (label != callFirestore && label != callPostgres) || sample.GetCounter().GetValue() != 1 {
					t.Fatalf("unexpected sample: %v", sample)
				}
			}
		case "omi_batch_shadow_firestore_calls_total":
			if len(family.GetMetric()) != 1 {
				t.Fatal("Firestore calls must have one caller")
			}
			if got := family.GetMetric()[0].GetLabel()[0].GetValue(); got != "batchshadowd:lookup" {
				t.Fatalf("unexpected caller: %q", got)
			}
		}
	}
	if len(want) != 0 {
		t.Errorf("missing metric families: %v", want)
	}
}
