package sessionstore

import (
	"context"
	"sync/atomic"
	"testing"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

type dueQueries struct{ scans atomic.Int32 }

func (q *dueQueries) TraceQueryStart(ctx context.Context, _ *pgx.Conn, data pgx.TraceQueryStartData) context.Context {
	if data.SQL == dueSQL {
		q.scans.Add(1)
	}
	return ctx
}

func (*dueQueries) TraceQueryEnd(context.Context, *pgx.Conn, pgx.TraceQueryEndData) {}

// Two replicas have separate pools. Count the actual history queries, not
// the later Firestore reads, which have a separate limit.
func TestDueScanSharedAcrossReplicas(t *testing.T) {
	f := newCoverFixture(t)
	var queries dueQueries
	other := New(f.pool, f.queue)
	other.Plans = f.Plans
	for _, store := range []*Store{f.Store, other} {
		cfg := f.pool.Config()
		cfg.ConnConfig.Tracer = &queries
		cfg.MaxConns = 1
		pool, err := pgxpool.NewWithConfig(t.Context(), cfg)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(pool.Close)
		store.DueReads = pool
	}
	settlePhone(t, f, freshPhone)
	f.exec(twoHours)
	f.exec("INSERT INTO queue_tenants(uid) VALUES ('neighbour') ON CONFLICT DO NOTHING")
	if err := other.resolveSpeech(t.Context(), "neighbour"); err != nil || queries.scans.Load() != 0 {
		t.Fatalf("unmetered owner scanned: %v", err)
	}
	for _, s := range []*Store{other, f.Store, other} {
		if got := speechOf(t, s, "owner"); got != 30 || queries.scans.Load() != 1 {
			t.Fatalf("speech %v scans %d", got, queries.scans.Load())
		}
	}
	f.exec(nextMinute)
	publishTogether(t, f, 30)
	if queries.scans.Load() != 2 || f.one(monthlyReserved) != 30 {
		t.Fatalf("next minute scans %d", queries.scans.Load())
	}
}
