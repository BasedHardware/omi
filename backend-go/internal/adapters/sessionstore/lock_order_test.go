package sessionstore

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// lockBench runs two writers of one owner that meet on a session row.
type lockBench struct {
	*Store
	t *testing.T
	a queue.Admitting
}

func withLockBench(t *testing.T, run func(lockBench)) {
	t.Helper()
	s, q := testStore(t)
	s.Plans = &PlanReader{} // Every upload here carries its plan.
	if err := q.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
		run(lockBench{Store: s, t: t, a: sc.Admitting()})
		return nil
	}); err != nil {
		t.Fatal(err)
	}
}

func (b lockBench) chunk(start float64) session.Chunk {
	return session.Chunk{UID: "owner", Key: session.Key("owner", start, sha256.Sum256([]byte("clip"))),
		CaptureStart: start, CaptureEnd: start + 1, State: session.Pending, Route: session.GPU,
		Object: session.ObjectRef{URI: "gs://test/a", Generation: 7}}
}

// upload admits chunks in the given order under a decision, which writes the owner's accounting.
func (b lockBench) upload(ctx context.Context, kind session.Kind, starts ...float64) error {
	var chunks []session.Chunk
	var keys []session.IdempotencyKey
	for _, start := range starts {
		chunks = append(chunks, b.chunk(start))
		keys = append(keys, b.chunk(start).Key)
	}
	details := session.UploadDetails{Files: 1, Lane: "fresh", Kind: kind,
		Plan:      &session.PlanObservation{Plan: "basic", Now: claimNow},
		Allowance: &session.AllowanceClaim{Funded: true, Period: claimMonth}}
	if kind != session.ExternalUpload {
		details.RecordRanges = []session.RecordRange{{Start: 0, End: 10000, Revision: 1}}
	}
	_, _, err := b.AdmitUpload(ctx, b.a, session.UploadHandle(keys), chunks, details)
	return err
}

// granted admits, claims and authorizes the chunk at start.
func (b lockBench) granted(kind session.Kind, start float64) Lease {
	b.t.Helper()
	if err := b.upload(b.t.Context(), kind, start); err != nil {
		b.t.Fatal(err)
	}
	leases, err := b.Claim(b.t.Context(), session.GPU, 1, 7200, time.Minute)
	if err != nil || len(leases) != 1 {
		b.t.Fatalf("claim = %v, %v", leases, err)
	}
	if ok, err := b.Authorize(b.t.Context(), b.a, leases[0].Chunk.Key, leases[0].Reservation()); err != nil || !ok {
		b.t.Fatalf("authorize = %t, %v", ok, err)
	}
	return leases[0]
}

func (b lockBench) settleWords(ctx context.Context, held Lease) error {
	changed, err := b.Settle(ctx, b.a, held.Chunk.Key, held.Reservation(),
		session.Result{Payload: json.RawMessage(`{}`), SpeechSeconds: 1, Paid: true})
	if err == nil && !changed {
		return errors.New("nothing settled")
	}
	return err
}

// race holds the session row, as a publication does while it writes, until both writers
// have run as far as they can. Postgres then hands the row to the first one.
func (b lockBench) race(id string, first, second func(context.Context) error) (err1, err2 error) {
	b.t.Helper()
	ctx, cancel := context.WithTimeout(b.t.Context(), 20*time.Second)
	defer cancel()
	publication, err := b.pool.Begin(ctx)
	if err != nil {
		b.t.Fatal(err)
	}
	defer func() {
		if undo := publication.Rollback(context.WithoutCancel(ctx)); undo != nil && !errors.Is(undo, pgx.ErrTxClosed) {
			b.t.Error(undo)
		}
	}()
	if _, err = publication.Exec(ctx, "SELECT FROM sessions WHERE uid='owner' AND session_id=$1 FOR NO KEY UPDATE", id); err != nil {
		b.t.Fatal(err)
	}
	one, two := make(chan error, 1), make(chan error, 1)
	go func() { one <- first(ctx) }()
	b.waiting(ctx, 1)
	go func() { two <- second(ctx) }()
	select {
	case err2 = <-two: // The second writer may skip a busy session instead of waiting.
		two <- err2
	case <-b.blocked(ctx, 2):
	}
	if err = publication.Rollback(ctx); err != nil {
		b.t.Fatal(err)
	}
	return <-one, <-two
}

func (b lockBench) waiting(ctx context.Context, n int) {
	b.t.Helper()
	<-b.blocked(ctx, n)
	if ctx.Err() != nil {
		b.t.Fatal("nothing waited for the session row")
	}
}

// blocked closes once n statements wait for a row.
func (b lockBench) blocked(ctx context.Context, n int) <-chan struct{} {
	done := make(chan struct{})
	go func() {
		defer close(done)
		for ; ctx.Err() == nil; time.Sleep(10 * time.Millisecond) {
			var found int
			if err := b.pool.QueryRow(ctx, `SELECT count(*) FROM pg_stat_activity
				WHERE datname=current_database() AND wait_event_type='Lock'`).Scan(&found); err != nil || found >= n {
				return
			}
		}
	}()
	return done
}

func (b lockBench) settled(want int) {
	b.t.Helper()
	var chunks, sessions int
	var seconds float64
	if err := b.pool.QueryRow(b.t.Context(), `SELECT (SELECT count(*) FROM session_chunks WHERE state='complete' AND result_revision>0),
		(SELECT count(*) FROM sessions WHERE revision>0),(SELECT speech_seconds FROM owner_usage)`).Scan(&chunks, &sessions, &seconds); err != nil {
		b.t.Fatal(err)
	}
	if chunks != want || sessions != want || seconds != float64(want) {
		b.t.Fatalf("settled %d chunks in %d sessions for %v s, want %d of each", chunks, sessions, seconds, want)
	}
}

// Every writer takes the session, then its chunks, then the owner's accounting. A pair
// that takes two of them in opposite orders deadlocks and Postgres kills one of them.
func TestWritersOfOneSessionTakeTheirLocksInOneOrder(t *testing.T) {
	const old, fresh, far = 100.0, 102.0, 5000.0
	settle := func(b lockBench, held Lease) func(context.Context) error {
		return func(ctx context.Context) error { return b.settleWords(ctx, held) }
	}
	upload := func(b lockBench, kind session.Kind, starts ...float64) func(context.Context) error {
		return func(ctx context.Context) error { return b.upload(ctx, kind, starts...) }
	}
	for name, run := range map[string]func(lockBench) (error, error){
		"a new chunk joins the session of a settling chunk": func(b lockBench) (error, error) {
			held := b.granted(session.ExternalUpload, old)
			return b.race(held.Chunk.SessionID, upload(b, session.ExternalUpload, fresh), settle(b, held))
		},
		"an upload repeats a settling chunk after a new one": func(b lockBench) (error, error) {
			held := b.granted(session.ExternalUpload, old)
			return b.race(held.Chunk.SessionID, upload(b, session.ExternalUpload, fresh, old), settle(b, held))
		},
		"an upload repeats a settling chunk before a new one": func(b lockBench) (error, error) {
			held := b.granted(session.ExternalUpload, old)
			return b.race(held.Chunk.SessionID, settle(b, held), upload(b, session.ExternalUpload, old, fresh))
		},
		"a recording repeats a settling chunk of another session": func(b lockBench) (error, error) {
			held := b.granted(session.WAL, old)
			return b.race(held.Chunk.SessionID, settle(b, held), upload(b, session.WAL, far, old))
		},
	} {
		t.Run(name, func(t *testing.T) {
			withLockBench(t, func(b lockBench) {
				first, second := run(b)
				if first != nil || second != nil {
					t.Fatalf("first writer: %v; second writer: %v", first, second)
				}
				b.settled(1)
			})
		})
	}
}

func TestSavedAudioAndARepeatedUploadTakeTheirLocksInOneOrder(t *testing.T) {
	withLockBench(t, func(b lockBench) {
		held := b.granted(session.ExternalUpload, 100)
		if err := b.settleWords(t.Context(), held); err != nil {
			t.Fatal(err)
		}
		saved, repeated := b.race(held.Chunk.SessionID, func(ctx context.Context) error {
			return b.SettleAudio(ctx, b.a, held.Chunk.SessionID, map[string][]string{"saved": {string(held.Chunk.Key)}}, true, time.Now())
		}, func(ctx context.Context) error { return b.upload(ctx, session.ExternalUpload, 100, 102) })
		if saved != nil || repeated != nil {
			t.Fatalf("saved audio: %v; upload: %v", saved, repeated)
		}
	})
}

// A saved vendor reply waits for its session's next free moment instead of holding its chunk.
func TestAVendorReplayPassesOverABusySession(t *testing.T) {
	withLockBench(t, func(b lockBench) {
		held := b.granted(session.ExternalUpload, 100)
		if _, err := b.pool.Exec(t.Context(), "UPDATE session_chunks SET route='soniox'"); err != nil {
			t.Fatal(err)
		}
		if err := b.RecordVendorReceipt(t.Context(), b.a, held.Chunk.Key, held.Reservation(),
			session.Result{Payload: json.RawMessage(`{}`), SpeechSeconds: 1, Paid: true}); err != nil {
			t.Fatal(err)
		}
		replay := func(ctx context.Context) error {
			_, err := b.ReplayVendorReceipt(ctx, session.Soniox)
			return err
		}
		uploaded, replayed := b.race(held.Chunk.SessionID, func(ctx context.Context) error {
			return b.upload(ctx, session.ExternalUpload, 102, 100)
		}, replay)
		if uploaded != nil || replayed != nil {
			t.Fatalf("upload: %v; replay: %v", uploaded, replayed)
		}
		if err := replay(t.Context()); err != nil {
			t.Fatal(err)
		}
		b.settled(1)
	})
}
