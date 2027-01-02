package sessionstore

import (
	"fmt"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	projection "github.com/BasedHardware/omi/backend-go/internal/recording"
	"github.com/BasedHardware/omi/backend-go/internal/recording/rules"
)

// seedDue adds n due Go recordings. The deferred ones have waited longest.
func seedDue(t *testing.T, s *Store, reason string, n int) {
	t.Helper()
	if _, err := s.pool.Exec(t.Context(), `INSERT INTO queue_tenants(uid) VALUES('owner') ON CONFLICT DO NOTHING`); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(t.Context(), `INSERT INTO recordings(uid,span_id,origin_id,conversation_id,engine,state,reason,observed_at,deadline_at)
 SELECT 'owner',id,id,id,'go','open',$1::text,now(),now()-CASE WHEN $1='' THEN interval '1 minute' ELSE interval '1 day' END
 FROM (SELECT 'r-'||$1||'-'||n AS id FROM generate_series(1,$2::int) n) ids`, reason, n); err != nil {
		t.Fatal(err)
	}
}

func claimReasons(t *testing.T, s *Store) map[string]int {
	t.Helper()
	rows, err := s.ClaimRecordings(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	got := map[string]int{}
	for _, r := range rows {
		got[r.Reason]++
	}
	return got
}

func TestClaimRecordingsTakesActiveRowsFirst(t *testing.T) {
	t.Parallel()
	s, _ := testStore(t)
	seedDue(t, s, "held_15m", 40)
	seedDue(t, s, "", 20)
	for i, want := range []map[string]int{
		{"": RecordingClaimLimit}, {"": 4, "held_15m": 12}, {"held_15m": 16}, {"held_15m": 12}, {},
	} {
		if got := claimReasons(t, s); fmt.Sprint(got) != fmt.Sprint(want) {
			t.Fatalf("claim %d took %v, want %v", i, got, want)
		}
	}
	// Every claim is a five minute lease that keeps the reason.
	var leased int
	if err := s.pool.QueryRow(t.Context(), `SELECT count(*) FROM recordings WHERE state='open' AND engine='go'
 AND deadline_at BETWEEN now()+interval '4 minutes' AND now()+interval '5 minutes'`).Scan(&leased); err != nil || leased != 60 {
		t.Fatalf("leased %d: %v", leased, err)
	}
}

func TestDueWritesYieldToObservations(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		change string
		lands  bool
	}{
		"unchanged":      {"reason=reason", true},
		"late frame":     {"observed_at=observed_at+interval '1 second'", false},
		"another state":  {"state='sealed'", false},
		"another claim":  {"deadline_at=now()", false},
		"python owns it": {"engine='python'", false},
		"new words":      {"words_rev=words_rev+1", false},
		"new parts":      {"parts_rev=parts_rev+1", false},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			s, q := testStore(t)
			ctx := t.Context()
			seedDue(t, s, "", 1)
			rows, err := s.ClaimRecordings(ctx)
			if err != nil || len(rows) != 1 {
				t.Fatalf("claimed %v: %v", rows, err)
			}
			if _, err = s.pool.Exec(ctx, "UPDATE recordings SET "+c.change); err != nil {
				t.Fatal(err)
			}
			if err = q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
				return s.DeferRecording(ctx, sc.Admitting(), rows[0], time.Hour, "held_1h")
			}); err != nil {
				t.Fatal(err)
			}
			var deferred bool
			if err = s.pool.QueryRow(ctx, `SELECT reason='held_1h' AND state='open' AND engine='go'
 AND deadline_at BETWEEN now()+interval '59 minutes' AND now()+interval '1 hour' FROM recordings`).Scan(&deferred); err != nil || deferred != c.lands {
				t.Fatalf("deferred %t, want %t: %v", deferred, c.lands, err)
			}
			if c.lands {
				// The deferral moved the deadline, so only a new claim could finish this row.
				if err = s.pool.QueryRow(ctx, "UPDATE recordings SET deadline_at=$1 RETURNING deadline_at", rows[0].Deadline).Scan(&rows[0].Deadline); err != nil {
					t.Fatal(err)
				}
			}
			if err = q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
				return s.FinishRecording(ctx, sc.Admitting(), rows[0], "erased")
			}); err != nil {
				t.Fatal(err)
			}
			var finished bool
			if err = s.pool.QueryRow(ctx, "SELECT state='erased' FROM recordings").Scan(&finished); err != nil || finished != c.lands {
				t.Fatalf("finished %t, want %t: %v", finished, c.lands, err)
			}
		})
	}
}

func TestDueReasonClearsWhenTheRowMoves(t *testing.T) {
	t.Parallel()
	finish := func(state string) func(*Store, queue.Admitting, DueRecording) error {
		return func(s *Store, a queue.Admitting, r DueRecording) error {
			return s.FinishRecording(t.Context(), a, r, state)
		}
	}
	for name, move := range map[string]func(*Store, queue.Admitting, DueRecording) error{
		"sealed": finish("sealed"), "words_saved": finish("words_saved"), "no_audio": finish("no_audio"), "erased": finish("erased"),
		"summary delivered": func(s *Store, a queue.Admitting, r DueRecording) error {
			if _, err := s.pool.Exec(t.Context(), "UPDATE recordings SET state='words_saved',words_rev=1,session_id='s'"); err != nil {
				return err
			}
			return s.WakeRecording(t.Context(), a, "s", r.Span, time.Now().Add(time.Minute))
		},
		"late frame": func(s *Store, a queue.Admitting, r DueRecording) error {
			return projection.Deliver(t.Context(), s, a, projection.SpanID(r.Span), projection.Fact{ID: "late", State: rules.Open, Engine: "go", At: time.Now().Add(time.Minute)})
		},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			s, q := testStore(t)
			seedDue(t, s, "held_6h", 1)
			rows, err := s.ClaimRecordings(t.Context())
			if err != nil || len(rows) != 1 || rows[0].Reason != "held_6h" {
				t.Fatalf("claimed %v: %v", rows, err)
			}
			if err = q.Tenant(t.Context(), "owner", func(sc *queue.Scope) error { return move(s, sc.Admitting(), rows[0]) }); err != nil {
				t.Fatal(err)
			}
			var reason string
			if err = s.pool.QueryRow(t.Context(), "SELECT reason FROM recordings").Scan(&reason); err != nil || reason != "" {
				t.Fatalf("kept reason %q: %v", reason, err)
			}
		})
	}
}

func TestActiveOverdueRecordings(t *testing.T) {
	t.Parallel()
	s, _ := testStore(t)
	ctx := t.Context()
	now := time.Date(2027, 1, 2, 18, 0, 0, 0, time.UTC)

	got, err := s.ActiveOverdueRecordings(ctx, now)
	if err != nil || got.ActiveOverdue != 0 || got.OldestSeconds != 0 {
		t.Fatalf("empty table: %+v %v", got, err)
	}
	if _, err = s.pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES('owner') ON CONFLICT DO NOTHING`); err != nil {
		t.Fatal(err)
	}
	insert := func(id, engine, state, reason string, words int64, deadline *time.Time) {
		t.Helper()
		if _, err := s.pool.Exec(ctx, `INSERT INTO recordings(uid,span_id,origin_id,conversation_id,engine,state,reason,words_rev,observed_at,deadline_at)
 VALUES('owner',$1,$1,$1,$2,$3,$4,$5,$6,$7)`, id, engine, state, reason, words, now, deadline); err != nil {
			t.Fatal(err)
		}
	}
	at := func(d time.Duration) *time.Time { v := now.Add(d); return &v }
	insert("active-open", "go", "open", "", 0, at(-120*time.Second))
	insert("active-sealed", "go", "sealed", "", 0, at(-420*time.Second))
	insert("active-words", "go", "words_saved", "", 1, at(-60*time.Second))
	insert("deferred", "go", "open", "held_6h", 0, at(-2*time.Hour))
	insert("future", "go", "open", "", 0, at(5*time.Minute))
	insert("python", "python", "open", "", 0, at(-3*time.Hour))
	insert("done", "go", "no_audio", "", 0, nil)

	got, err = s.ActiveOverdueRecordings(ctx, now)
	if err != nil || got.ActiveOverdue != 3 || got.OldestSeconds != 420 {
		t.Fatalf("mixed rows: %+v want {ActiveOverdue:3 OldestSeconds:420}: %v", got, err)
	}
}
