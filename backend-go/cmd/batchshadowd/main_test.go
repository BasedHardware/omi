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
	if closeErr := closeLeader(ctx, first); closeErr != nil {
		t.Fatal(closeErr)
	}
	second, err = acquireLeader(ctx, pool)
	if err != nil {
		t.Fatal(err)
	}
	if err := closeLeader(ctx, second); err != nil {
		t.Fatal(err)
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

func TestMetricsExposeOnlyShadowDestinationsAndReaderCallers(t *testing.T) {
	t.Parallel()
	m := newMetrics()
	m.firestoreCall("batchshadowd:lookup")
	m.postgresCall()
	families, err := m.registry.Gather()
	if err != nil {
		t.Fatal(err)
	}
	for _, family := range families {
		switch family.GetName() {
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
			if got := family.GetMetric()[0].GetLabel()[0].GetValue(); got != "batchshadowd:lookup" {
				t.Fatalf("unexpected caller: %q", got)
			}
		}
	}
}
