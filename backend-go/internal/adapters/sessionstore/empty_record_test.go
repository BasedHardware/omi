package sessionstore

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Hold the owner usage row until both settlements are waiting. A writer
// taking the session before usage would now deadlock with its sibling.
func TestNativeRecordConcurrentEmptyAndWords(t *testing.T) {
	s, q := testStore(t)
	s.FinishUnavailable = true
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	d := session.UploadDetails{Kind: session.NativeRecord, Files: 2, Lane: "fresh", RecordRanges: []session.RecordRange{{Start: 100, End: 120, Revision: 1}}}
	parts, err := admitRecord(t, s, q, d, recordChunk(100, "first", "recording"), recordChunk(103, "second", "recording"))
	if err != nil {
		t.Fatal(err)
	}
	leases, err := s.Claim(ctx, session.GPU, 2, 30, time.Minute)
	if err != nil || len(leases) != 2 {
		t.Fatal(len(leases), err)
	}
	err = q.Tenant(ctx, recordOwner, func(sc *queue.Scope) error {
		for _, l := range leases {
			ok, e := s.Authorize(ctx, sc.Admitting(), l.Chunk.Key, l.Reservation())
			if e != nil {
				return e
			}
			if !ok {
				return session.ErrLease
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	block, err := s.pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if undo := block.Rollback(context.Background()); undo != nil && !errors.Is(undo, pgx.ErrTxClosed) {
			t.Error(undo)
		}
	}()
	if err = meterOwner(ctx, block, recordOwner, session.Result{}); err != nil {
		t.Fatal(err)
	}
	results := make(chan error, 2)
	for i, l := range leases {
		go func() {
			results <- q.Tenant(ctx, recordOwner, func(sc *queue.Scope) error {
				r := session.Result{Paid: true, GPUHeard: i == 1}
				if i == 0 {
					r.Payload = []byte(`{"words":[{"word":"yes"}]}`)
					r.SpeechSeconds = 1
				}
				changed, e := s.Settle(ctx, sc.Admitting(), l.Chunk.Key, l.Reservation(), r)
				if e == nil && !changed {
					return errors.New("unchanged settlement")
				}
				return e
			})
		}()
		for {
			var n int
			err = s.pool.QueryRow(ctx, `SELECT count(*) FROM pg_stat_activity WHERE datname=current_database()
 AND wait_event_type='Lock' AND state='active' AND pid<>pg_backend_pid()`).Scan(&n)
			if err != nil {
				t.Fatal(err)
			}
			if n >= i+1 {
				break
			}
			time.Sleep(5 * time.Millisecond)
		}
	}
	if err = block.Rollback(ctx); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		if e := <-results; e != nil {
			t.Error(e)
		}
	}
	var calls, seconds, stamped int
	err = s.pool.QueryRow(ctx, `SELECT paid_calls,speech_seconds,(SELECT count(*) FROM session_chunks WHERE result_revision IS NOT NULL)
 FROM owner_usage WHERE uid=$1`, recordOwner).Scan(&calls, &seconds, &stamped)
	if err != nil || calls != 2 || seconds != 1 || stamped != 1 || parts[0].SessionID != parts[1].SessionID {
		t.Fatalf("calls=%d seconds=%d revisions=%d err=%v", calls, seconds, stamped, err)
	}
}

// Stop a mixed upload after binding its new part and before updating the
// repeated one. A direct report must still leave the repeat unlocked.
func TestNativeTerminalReportWaitsBeforeTakingTheRepeatedPart(t *testing.T) {
	for _, kind := range []string{"handover", "held", "words", "silence"} {
		t.Run(kind, func(t *testing.T) { checkAdmissionBarrier(t, kind) })
	}
}

func checkAdmissionBarrier(t *testing.T, kind string) {
	t.Helper()
	s, q := testStore(t)
	s.FinishUnavailable = true
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	d := session.UploadDetails{Kind: session.NativeRecord, Files: 1, Lane: "fresh", RecordRanges: []session.RecordRange{{Start: 100, End: 120, Revision: 1}}}
	parts, err := admitRecord(t, s, q, d, recordChunk(100, "first", "recording"))
	if err != nil {
		t.Fatal(err)
	}
	leases, err := s.Claim(ctx, session.GPU, 1, 30, time.Minute)
	if err != nil || len(leases) != 1 {
		t.Fatal(len(leases), err)
	}
	l := leases[0]
	if err = q.Tenant(ctx, recordOwner, func(sc *queue.Scope) error {
		ok, e := s.Authorize(ctx, sc.Admitting(), l.Chunk.Key, l.Reservation())
		if e == nil && !ok {
			return session.ErrLease
		}
		return e
	}); err != nil {
		t.Fatal(err)
	}
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if e := tx.Rollback(context.Background()); e != nil && !errors.Is(e, pgx.ErrTxClosed) {
			t.Error(e)
		}
	}()
	if err = s.lockUpload(ctx, tx, recordOwner); err != nil {
		t.Fatal(err)
	}
	if _, err = tx.Exec(ctx, "SELECT FROM sessions WHERE uid=$1 AND session_id=$2 FOR NO KEY UPDATE", recordOwner, parts[0].SessionID); err != nil {
		t.Fatal(err)
	}
	done := make(chan error, 1)
	go func() {
		done <- q.Tenant(ctx, recordOwner, func(sc *queue.Scope) error {
			ok, e := finishDuringAdmission(ctx, s, sc.Admitting(), l, kind)
			if e == nil && !ok {
				return session.ErrLease
			}
			return e
		})
	}()
	for {
		var waiting bool
		err = s.pool.QueryRow(ctx, `SELECT EXISTS(SELECT FROM pg_stat_activity WHERE datname=current_database()
   AND $1::int=ANY(pg_blocking_pids(pid)))`, int(tx.Conn().PgConn().PID())).Scan(&waiting)
		if err != nil {
			t.Fatal(err)
		}
		if waiting {
			break
		}
		time.Sleep(5 * time.Millisecond)
	}
	if _, err = tx.Exec(ctx, "SELECT FROM session_chunks WHERE uid=$1 AND chunk_key=$2 FOR NO KEY UPDATE NOWAIT", recordOwner, l.Chunk.Key); err != nil {
		t.Fatal(err)
	}
	if err = tx.Rollback(ctx); err != nil {
		t.Fatal(err)
	}
	if err = <-done; err != nil {
		t.Fatal(err)
	}
}

func finishDuringAdmission(ctx context.Context, s *Store, a queue.Admitting, l Lease, kind string) (bool, error) {
	if kind == "handover" {
		return s.HandoverGPU(ctx, a, l.Chunk.Key, l.Reservation(), 3, true, nil)
	}
	result := session.Result{Paid: true, GPUHeard: kind == "held"}
	if kind == "words" {
		result.Payload = []byte(`{"words":[{"word":"yes"}]}`)
		result.SpeechSeconds = 1
	}
	return s.Settle(ctx, a, l.Chunk.Key, l.Reservation(), result)
}
