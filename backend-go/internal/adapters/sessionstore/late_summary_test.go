package sessionstore

import (
	"context"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
	"github.com/BasedHardware/omi/backend-go/internal/session/rules"
)

type summaryLog struct {
	disposition session.SummaryDisposition
	rows        []session.Session
}

func (l *summaryLog) EnqueueSession(_ context.Context, _ queue.Admitting, row session.Session, _ time.Time) (session.SummaryDisposition, error) {
	l.rows = append(l.rows, row)
	return l.disposition, nil
}

type flushResult struct{ err error }

func (flushResult) Initialize(context.Context, queue.Admitting, session.Session) (session.Conversation, error) {
	return session.Conversation{}, session.ErrInvalid
}

func (f flushResult) Flush(context.Context, queue.Admitting, session.Session, []session.Chunk) error {
	return f.err
}

// lateBench is one session whose notes were requested days after its last chunk.
type lateBench struct {
	t   *testing.T
	s   *Store
	q   *queue.Store
	out summaryLog
	now time.Time
}

func newLateBench(t *testing.T) *lateBench {
	t.Helper()
	s, q := testStore(t)
	b := &lateBench{t: t, s: s, q: q, now: time.Now(), out: summaryLog{disposition: session.SummaryAccepted}}
	b.exec(`INSERT INTO queue_tenants(uid) VALUES ('owner')`)
	b.exec(`INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed,last_chunk_at,summary_at)
		VALUES ('owner','sid','cid',1,2,1,1,now()-interval '3 days',now()-interval '2 days')`)
	b.chunk("first", 1, "")
	return b
}

func (b *lateBench) exec(sql string, args ...any) {
	b.t.Helper()
	if _, err := b.s.pool.Exec(b.t.Context(), sql, args...); err != nil {
		b.t.Fatal(err)
	}
}

func (b *lateBench) chunk(key string, revision int64, set string) {
	b.t.Helper()
	b.exec(`INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,result,result_revision)
		VALUES ('owner',$1,'sid',1,2,'complete','{}',$2)`, key, revision)
	if set != "" {
		b.exec(`UPDATE sessions SET last_result_at=now()-interval '1 minute',dirty_since=now()-interval '1 minute',` + set + ` WHERE session_id='sid'`)
	}
}

// words settles one late chunk.
func (b *lateBench) words(key string, revision int64) {
	b.t.Helper()
	b.chunk(key, revision, "revision=revision+1")
}

func (b *lateBench) scope(fn func(queue.Admitting) error) {
	b.t.Helper()
	if err := b.q.Tenant(b.t.Context(), "owner", func(sc *queue.Scope) error { return fn(sc.Admitting()) }); err != nil {
		b.t.Fatal(err)
	}
}

func (b *lateBench) publish(at time.Time, result error) {
	b.t.Helper()
	b.scope(func(a queue.Admitting) error { return b.s.Publish(b.t.Context(), a, "sid", at, flushResult{result}) })
}

// poll runs one summary pass and reports how many requests it made.
func (b *lateBench) poll(at time.Time) int {
	b.t.Helper()
	targets, err := b.s.SummaryTargets(b.t.Context(), at, 10)
	if err != nil {
		b.t.Fatal(err)
	}
	before := len(b.out.rows)
	b.scope(func(a queue.Admitting) error {
		for _, target := range targets {
			if err := b.s.Summarize(b.t.Context(), a, target, at, &b.out); err != nil {
				return err
			}
		}
		return nil
	})
	return len(b.out.rows) - before
}

type lateState struct {
	asked, dirty bool
	retry        *time.Time
	mark         string
	late         int64
}

func (b *lateBench) state() lateState {
	b.t.Helper()
	var s lateState
	if err := b.s.pool.QueryRow(b.t.Context(), `SELECT summary_at IS NOT NULL,dirty_since IS NOT NULL,summary_retry_at,
		COALESCE(summary_disposition,''),COALESCE(summary_attempts,0) FROM sessions WHERE session_id='sid'`).
		Scan(&s.asked, &s.dirty, &s.retry, &s.mark, &s.late); err != nil {
		b.t.Fatal(err)
	}
	return s
}

func (b *lateBench) sealed() bool {
	b.t.Helper()
	drained, err := b.s.SealEpoch(b.t.Context(), "owner", 1)
	if err != nil {
		b.t.Fatal(err)
	}
	return drained
}

func TestLateWordsAskForNotesOnceAfterTheQuietPeriod(t *testing.T) {
	t.Parallel()
	b := newLateBench(t)
	if !b.sealed() {
		t.Fatal("finished session holds the seal")
	}
	b.words("second", 2)
	b.publish(b.now, nil)
	// A later piece moves the quiet period, although every chunk arrived days ago.
	b.words("third", 3)
	b.publish(b.now.Add(5*time.Minute), nil)
	if got := b.state(); got.asked || got.mark != "reopened" || got.late != 0 {
		t.Fatalf("reopened: %+v", got)
	}
	if b.sealed() {
		t.Fatal("sealed over the notes that late words are owed")
	}
	if n := b.poll(b.now.Add(14 * time.Minute)); n != 0 {
		t.Fatalf("asked %d times inside the quiet period", n)
	}
	if n := b.poll(b.now.Add(16 * time.Minute)); n != 1 {
		t.Fatalf("asked %d times after it", n)
	}
	if row := b.out.rows[0]; !row.SummaryReopened || row.Revision != 3 || row.Flushed != 3 {
		t.Fatalf("request: %+v", row)
	}
	if n := b.poll(b.now.Add(24 * time.Hour)); n != 0 || !b.state().asked || b.state().late != 1 || !b.sealed() {
		t.Fatalf("asked %d more times, or the seal never closes", n)
	}
}

func TestOnlyNewWordsReopenNotes(t *testing.T) {
	t.Parallel()
	for name, tc := range map[string]struct {
		result error
		change func(*lateBench)
	}{
		// Silence and failure settle without a revision, so there is nothing to flush.
		"silent chunk": {change: func(b *lateBench) {
			b.exec(`INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,metadata)
				SELECT uid,'quiet',session_id,1,2,'complete',metadata FROM session_chunks`)
		}},
		"rewrite without new words": {change: func(b *lateBench) {
			b.exec(`UPDATE sessions SET revision=2,dirty_since=now()-interval '1 minute',last_result_at=now()-interval '1 minute'`)
		}},
		"conversation takes no more": {result: session.ClosedError{Keys: []session.IdempotencyKey{"second"}},
			change: func(b *lateBench) { b.words("second", 2) }},
		"audio of another kind": {change: func(b *lateBench) {
			b.exec(`UPDATE sessions SET kind='wal'`)
			b.words("second", 2)
		}},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			b := newLateBench(t)
			tc.change(b)
			b.publish(b.now, tc.result)
			if got := b.state(); !got.asked || got.dirty || got.mark != "" || got.late != 0 {
				t.Fatalf("state: %+v", got)
			}
		})
	}
	t.Run("failed flush", func(t *testing.T) {
		t.Parallel()
		b := newLateBench(t)
		b.words("second", 2)
		b.scope(func(a queue.Admitting) error {
			if err := b.s.Publish(t.Context(), a, "sid", b.now, flushResult{context.DeadlineExceeded}); err == nil {
				t.Error("flush error lost")
			}
			return nil
		})
		if got := b.state(); !got.asked {
			t.Fatalf("reopened without the words: %+v", got)
		}
		// The writer had stored the words, so the retry flushes nothing new but still owes the notes.
		b.publish(b.now, nil)
		if got := b.state(); got.asked || got.mark != "reopened" {
			t.Fatalf("retry: %+v", got)
		}
	})
	t.Run("first notes still owed", func(t *testing.T) {
		t.Parallel()
		b := newLateBench(t)
		b.exec(`UPDATE sessions SET summary_at=NULL`)
		b.words("second", 2)
		b.publish(b.now, nil)
		if got := b.state(); got.mark != "" || got.late != 0 || got.retry != nil {
			t.Fatalf("first request counted as late: %+v", got)
		}
	})
}

func TestWordsThatMakeNoLateRequestAreNotCounted(t *testing.T) {
	t.Parallel()
	b := newLateBench(t)
	for i, tc := range []struct {
		disposition session.SummaryDisposition
		late        int64
	}{
		{session.SummaryParked, 0},          // Refused, or it joined a run that waits for the daily limit.
		{session.SummaryAlreadyAccepted, 1}, // The outbox took it, and SQL lost the receipt.
		{session.SummaryAccepted, 2},
	} {
		b.words(string(rune('a'+i)), int64(i)+2)
		at := b.now.Add(time.Duration(i) * time.Hour)
		b.publish(at, nil)
		b.out.disposition = tc.disposition
		if n := b.poll(at.Add(lateSummaryGap + time.Minute)); n != 1 || !b.state().asked || b.state().late != tc.late {
			t.Fatalf("%v: asked %d times, %+v", tc.disposition, n, b.state())
		}
	}
	// The first notes of a session are never late.
	b.exec(`UPDATE sessions SET summary_at=NULL,summary_disposition=NULL,summary_attempts=NULL`)
	if n := b.poll(b.now.Add(24 * time.Hour)); n != 1 || b.state().late != 0 {
		t.Fatalf("first request: %+v", b.state())
	}
}

func TestLateNotesAreSpacedAndLimitedPerConversation(t *testing.T) {
	t.Parallel()
	b := newLateBench(t)
	at := b.now
	for i := range int64(lateSummaryLimit) {
		b.words(string(rune('a'+i)), i+2)
		b.publish(at, nil)
		got := b.state()
		wait := rules.SummaryIdle
		if i > 0 {
			wait = lateSummaryGap // The last request was made at this same moment.
		}
		if got.asked || got.late != i || got.retry == nil || got.retry.Sub(at).Round(time.Minute) != wait {
			t.Fatalf("rebuild %d: %+v, want a wait of %v", i+1, got, wait)
		}
		at = at.Add(wait + time.Second)
		if n := b.poll(at); n != 1 {
			t.Fatalf("rebuild %d asked %d times", i+1, n)
		}
		b.exec(`UPDATE sessions SET summary_at=$1`, at) // Move the database clock along.
	}
	b.words("over", lateSummaryLimit+2)
	b.publish(at, nil)
	if got := b.state(); !got.asked || got.dirty || got.mark != "late_capped" || got.late != lateSummaryLimit || got.retry != nil {
		t.Fatalf("past the limit: %+v", got)
	}
	if n := b.poll(at.Add(time.Hour)); n != 0 || !b.sealed() {
		t.Fatalf("asked %d times past the limit, or the seal is held", n)
	}
}
