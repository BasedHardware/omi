package sessionstore

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type timedOutDispatch struct{ cancel context.CancelFunc }

func (d timedOutDispatch) EnqueueSession(ctx context.Context, _ queue.Admitting, _ session.Session, _ time.Time) (session.SummaryDisposition, error) {
	d.cancel()
	return session.SummaryDeferred, ctx.Err()
}

type summaryResult struct {
	disposition session.SummaryDisposition
	err         error
}

func (r summaryResult) EnqueueSession(context.Context, queue.Admitting, session.Session, time.Time) (session.SummaryDisposition, error) {
	return r.disposition, r.err
}

func TestSummaryDispositionGatesEpochSeal(t *testing.T) {
	s, q := testStore(t)
	for _, tc := range []struct {
		name     string
		result   summaryResult
		terminal bool
	}{
		{"accepted", summaryResult{session.SummaryAccepted, nil}, true},
		{"already", summaryResult{session.SummaryAlreadyAccepted, nil}, true},
		{"parked", summaryResult{session.SummaryParked, nil}, true},
		{"transient", summaryResult{session.SummaryDeferred, context.DeadlineExceeded}, false},
		{"deferred", summaryResult{session.SummaryDeferred, nil}, false},
		{"unconfigured", summaryResult{session.SummaryUnconfigured, nil}, false},
		{"unknown", summaryResult{255, nil}, false},
		{"error", summaryResult{session.SummaryAccepted, session.ErrInvalid}, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			ctx := t.Context()
			uid := tc.name
			if _, err := s.pool.Exec(ctx, "INSERT INTO queue_tenants(uid) VALUES ($1)", uid); err != nil {
				t.Fatal(err)
			}
			if _, err := s.pool.Exec(ctx, `INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed)
                VALUES ($1,'sid','cid',1,2,1,1)`, uid); err != nil {
				t.Fatal(err)
			}
			now := time.Now().Add(time.Hour)
			check := func(result summaryResult, terminal bool) {
				t.Helper()
				err := q.Tenant(ctx, uid, func(sc *queue.Scope) error {
					return s.Summarize(ctx, sc.Admitting(), SummaryTarget{UID: uid, ID: "sid", Revision: 1}, now, result)
				})
				if !errors.Is(err, result.err) {
					t.Fatalf("summarize: %v", err)
				}
				var marked bool
				var retryAt *time.Time
				if err = s.pool.QueryRow(ctx, "SELECT summary_at IS NOT NULL, summary_retry_at FROM sessions WHERE uid=$1", uid).Scan(&marked, &retryAt); err != nil {
					t.Fatal(err)
				}
				if result.err == nil || result.disposition == session.SummaryDeferred {
					if terminal && retryAt != nil || !terminal && (retryAt == nil || !retryAt.Equal(now.Add(summaryBackoff).Truncate(time.Microsecond))) {
						t.Fatalf("terminal=%t retry_at=%v now=%v", terminal, retryAt, now)
					}
				}
				drained, err := s.SealEpoch(ctx, uid, 1)
				if err != nil || drained != terminal || marked != terminal {
					t.Fatalf("marked=%t drained=%t want=%t err=%v", marked, drained, terminal, err)
				}
			}
			check(tc.result, tc.terminal)
			if !tc.terminal {
				now = now.Add(summaryBackoff)
				check(summaryResult{session.SummaryAccepted, nil}, true)
			}
		})
	}
}

func TestSummaryTargetsRotateDeferredBatch(t *testing.T) {
	s, q := testStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed,last_chunk_at)
		SELECT 'owner',i::text,i::text,1,2,1,1,now()+i*interval '1 second' FROM generate_series(1,33) i`); err != nil {
		t.Fatal(err)
	}
	now := time.Now().Add(time.Hour)
	targets := func(at time.Time) []SummaryTarget {
		t.Helper()
		rows, err := s.SummaryTargets(ctx, at, 32)
		if err != nil {
			t.Fatal(err)
		}
		return rows
	}
	summarize := func(id string, d session.SummaryDisposition) {
		t.Helper()
		work, cancel := context.WithCancel(ctx)
		defer cancel()
		var out session.SummaryOutbox = summaryResult{disposition: d}
		var dispatchErr error
		if d == session.SummaryDeferred {
			out = timedOutDispatch{cancel}
			dispatchErr = context.Canceled
		}
		if err := q.Tenant(work, "owner", func(sc *queue.Scope) error {
			return s.Summarize(work, sc.Admitting(), SummaryTarget{UID: "owner", ID: id, Revision: 1}, now, out)
		}); !errors.Is(err, dispatchErr) {
			t.Fatal(err)
		}
	}
	first := targets(now)
	if len(first) != 32 {
		t.Fatalf("first batch: %v", first)
	}
	for i, row := range first {
		d := session.SummaryDeferred
		if i%2 == 1 {
			d = session.SummaryUnconfigured
		}
		summarize(row.ID, d)
	}
	if rows := targets(now.Add(10 * time.Second)); len(rows) != 1 || rows[0].ID != "33" {
		t.Fatalf("next batch: %v", rows)
	}
	if rows := targets(now.Add(summaryBackoff)); len(rows) != 32 || rows[0].ID != "33" {
		t.Fatalf("late poll: %v", rows)
	}
	summarize("33", session.SummaryAccepted)
	var marked int
	if err := s.pool.QueryRow(ctx, `SELECT count(*) FROM sessions WHERE summary_at IS NOT NULL AND session_id='33'`).Scan(&marked); err != nil || marked != 1 {
		t.Fatalf("marked=%d err=%v", marked, err)
	}
	if rows := targets(now.Add(summaryBackoff)); len(rows) != 32 {
		t.Fatalf("retries: %v", rows)
	}
}

func TestSummaryRetrySessions(t *testing.T) {
	s, _ := testStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES ('a'),('b')`); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx, `INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed,summary_retry_at,summary_disposition,summary_committed_retries)
 VALUES ('a','same','one',1,2,1,1,now(),'deferred',300),
 ('b','same','two',1,2,1,1,now()+interval '5 minutes',NULL,NULL),
 ('a','late','three',1,2,1,1,now(),'reopened',NULL),
 ('a','old','five',1,2,1,1,now()-interval '6 minutes','deferred',10),
 ('a','future','six',1,2,1,1,now()+interval '1 hour','deferred',1),
 ('a','new','four',1,2,1,1,NULL,NULL,NULL)`); err != nil {
		t.Fatal(err)
	}
	check := func(want int64) {
		t.Helper()
		if n, err := s.SummaryRetrySessions(ctx); err != nil || n != want {
			t.Fatalf("retry sessions = %d, %v, want %d", n, err, want)
		}
	}
	check(2)
	if _, err := s.pool.Exec(ctx, `UPDATE sessions SET summary_retry_at=NULL,summary_at=now() WHERE session_id='same'`); err != nil {
		t.Fatal(err)
	}
	check(0)
}

func TestReopenedSummaryDeletionGrace(t *testing.T) {
	b := newLateBench(t)
	b.s.SummaryRevision = "first"
	b.words("late", 2)
	b.publish(b.now, nil)
	now := b.now.Add(time.Hour)
	targets, err := b.s.SummaryTargets(t.Context(), now, 10)
	if err != nil || len(targets) != 1 {
		t.Fatalf("expected one reopened summary: %v %v", targets, err)
	}
	b.scope(func(a queue.Admitting) error {
		err := b.s.Summarize(t.Context(), a, targets[0], now, summaryResult{session.SummaryDeferred, docstore.ErrOwnerPendingDeletion})
		if !errors.Is(err, docstore.ErrOwnerDeleting) {
			t.Fatalf("expected deletion fence: %v", err)
		}
		return nil
	})
	if got := b.state(); got.mark != "reopened" || got.late != 0 || got.asked || got.retry == nil {
		t.Fatalf("lost reopened obligation: %+v", got)
	}
	if b.poll(now.Add(5*time.Minute-time.Second)) != 0 || b.poll(now.Add(5*time.Minute)) != 1 || b.poll(now.Add(6*time.Minute)) != 0 {
		t.Fatal("expected one late request at the end of the grace retry delay")
	}
}
