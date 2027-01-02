package sessionstore

import (
	"context"
	"sync"
	"sync/atomic"
	"testing"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/session"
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
		store.DueTenants, err = f.queue.OpenTenantPool(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(store.DueTenants.Close)
	}
	settlePhone(t, f, freshPhone)
	f.exec(twoHours)
	f.exec("INSERT INTO queue_tenants(uid) VALUES ('neighbour') ON CONFLICT DO NOTHING")
	if err := other.resolveSpeech(t.Context(), "neighbour", heldReleaseTime, &recordingLook{limit: recordedReads}); err != nil || queries.scans.Load() != 0 {
		t.Fatalf("unmetered owner scanned: %v", err)
	}
	for _, s := range []*Store{other, f.Store, other} {
		if got := speechOf(t, s, "owner"); got != 30 || queries.scans.Load() != 1 {
			t.Fatalf("speech %v scans %d", got, queries.scans.Load())
		}
	}
	f.exec(nextMinute)
	var burst sync.WaitGroup
	for range 10 {
		for _, pod := range []*Store{f.Store, other} {
			burst.Go(func() {
				all, _, _, err := pod.OwnerSpeech(t.Context(), "owner")
				if err != nil || all[thisMonth()] != 30 {
					t.Errorf("receipt during burst: %v %v", all, err)
				}
			})
		}
	}
	burst.Wait()
	if queries.scans.Load() != 2 || f.one(monthlyReserved) != 30 {
		t.Fatalf("next minute scans %d", queries.scans.Load())
	}
}

func TestDueScanFinishesTruncatedHistoryOnNextPass(t *testing.T) {
	f := newCoverFixture(t)
	settlePhone(t, f, freshPhone)
	const files = recordedWindows + 5
	for i := 1; i < files; i++ {
		admitWithMetadata(t, f.Store, "owner", 1000+float64(i)*86400, 40, freshPhone,
			&session.AllowanceClaim{Period: thisMonth(), Seconds: 40 * files})
		settleNext(t, f.Store, "owner", session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":30}`)})
	}
	f.exec("UPDATE session_chunks SET settled_at=statement_timestamp()-interval '24 hours'")
	if got := speechOf(t, f.Store, "owner"); got != recordedWindows*30 || f.one(dueCount) != 5 || f.one(monthlyReserved) != files*30 {
		t.Fatalf("first pass: speech %v pending %v reserved %v", got, f.one(dueCount), f.one(monthlyReserved))
	}
	f.exec(nextMinute)
	if got := speechOf(t, f.Store, "owner"); got != files*30 || f.one(dueCount) != 0 || f.one(monthlyReserved) != files*30 {
		t.Fatalf("second pass: speech %v pending %v reserved %v", got, f.one(dueCount), f.one(monthlyReserved))
	}
}

func TestDueScanRecoversAfterReplicaDisconnect(t *testing.T) {
	f := newCoverFixture(t)
	settlePhone(t, f, freshPhone)
	f.exec(twoHours)
	ctx := t.Context()
	// The first replica disappears immediately after committing the clock.
	conn, err := f.pool.Acquire(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Release()
	if tag, err := conn.Exec(ctx, takeScanSQL, "owner"); err != nil || tag.RowsAffected() != 1 {
		t.Fatalf("claim %v %v", tag, err)
	}
	if err := conn.Conn().Close(ctx); err != nil {
		t.Fatal(err)
	}
	other := New(f.pool, f.queue)
	other.Plans = f.Plans
	if got := speechOf(t, other, "owner"); got != 0 || f.one(dueCount) != 1 {
		t.Fatalf("premature decision: %v", got)
	}
	f.exec(nextMinute)
	for range 2 {
		if got := speechOf(t, other, "owner"); got != 30 || f.one(dueCount) != 0 || f.one(monthlyReserved) != 30 {
			t.Fatalf("recovered speech: %v", got)
		}
	}
}

func dueAt(t *testing.T, f coverFixture, start float64) {
	t.Helper()
	admitWithMetadata(t, f.Store, "owner", start, 40, freshPhone, &session.AllowanceClaim{Period: thisMonth(), Seconds: 4000})
	settleNext(t, f.Store, "owner", session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":30}`)})
}

func TestDueScanCrowdedWindowKeepsOnlyUnprovedReservation(t *testing.T) {
	f := newCoverFixture(t)
	f.Plans.Clock = clock.System{}
	f.crowd(100000, recordedReads+5)
	dueAt(t, f, 120000)
	for i := 1; i < 5; i++ {
		dueAt(t, f, 100000+float64(i)*10*86400)
	}
	f.exec("UPDATE session_chunks SET settled_at=statement_timestamp()-interval '25 hours'")
	for range 2 {
		if got := speechOf(t, f.Store, "owner"); got != 120 || f.one(dueCount) != 1 || f.one(monthlyReserved) != 150 {
			t.Fatalf("speech %v pending %v reserved %v", got, f.one(dueCount), f.one(monthlyReserved))
		}
		f.exec(nextMinute)
	}
}

func TestDueScanPrioritizesOverdueFiles(t *testing.T) {
	for _, kind := range []string{"held", "grace"} {
		t.Run(kind, func(t *testing.T) {
			f := newCoverFixture(t)
			f.Plans.Clock = clock.System{}
			for i := 40; i < 45; i++ {
				dueAt(t, f, 1000+float64(i)*86400)
			}
			f.exec("UPDATE session_chunks SET settled_at=statement_timestamp()-interval '25 hours'")
			pending := 0
			for i := range recordedWindows {
				at := 1000 + float64(i)*86400
				if kind == "held" {
					admitWithMetadata(t, f.Store, "owner", at, 40, iPhoneClip, &session.AllowanceClaim{Period: thisMonth()})
				} else {
					dueAt(t, f, at)
					pending++
				}
			}
			if got := speechOf(t, f.Store, "owner"); got != 150 || f.one(dueCount) != float64(pending) {
				t.Fatalf("speech %v pending %v", got, f.one(dueCount))
			}
			f.exec(twoHours)
			f.exec(nextMinute)
			if got := speechOf(t, f.Store, "owner"); got != 150+30*float64(pending) || f.one(dueCount) != 0 {
				t.Fatalf("later speech %v pending %v", got, f.one(dueCount))
			}
		})
	}
}

func TestDueScanDamagedRecordingOnlyDefersOverlap(t *testing.T) {
	f := newCoverFixture(t)
	f.Plans.Clock = clock.System{}
	for _, start := range []float64{50000, 50100, 50200} {
		dueAt(t, f, start)
	}
	f.exec(twoHours)
	var damaged atomic.Int32
	f.ObserveDamage = func() { damaged.Add(1) }
	f.conversation("gone", with(damagedRangeRow(50000, 50040, 50000), "deleted", true))
	f.conversation("card", with(damagedRangeRow(50100, 50140, 50100), "v3_derived", true))
	f.conversation("repeat", recording(50200, span{50200, 50240}))
	if got := speechOf(t, f.Store, "owner"); got != 30 || f.one(dueCount) != 1 || f.one(monthlyReserved) != 60 {
		t.Fatalf("speech %v pending %v reserved %v", got, f.one(dueCount), f.one(monthlyReserved))
	}
	if got := damaged.Load(); got != 1 {
		t.Fatalf("damage observations = %d, want only the non-deleted card", got)
	}
	f.conversation("gone", with(recording(50000, span{50000, 50040}), "deleted", true))
	f.exec(nextMinute)
	if got := speechOf(t, f.Store, "owner"); got != 30 || f.one(dueCount) != 0 || f.one(monthlyReserved) != 30 {
		t.Fatalf("after repair: speech %v pending %v reserved %v", got, f.one(dueCount), f.one(monthlyReserved))
	}
}
