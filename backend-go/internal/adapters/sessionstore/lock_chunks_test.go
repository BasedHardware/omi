package sessionstore

import (
	"context"
	"encoding/json"
	"errors"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// meet lets two writers queue for the row that both take first, in this order, and frees it.
func (b lockBench) meet(query string, first, second func(context.Context) error) (err1, err2 error) {
	b.t.Helper()
	ctx, cancel := context.WithTimeout(b.t.Context(), 20*time.Second)
	defer cancel()
	one, two := make(chan error, 1), make(chan error, 1)
	b.whileHeld(query, func(held context.Context) {
		go func() { one <- first(ctx) }()
		b.waiting(held, 1)
		go func() { two <- second(ctx) }()
		b.waiting(held, 2)
	})
	return <-one, <-two
}

// A deletion goes through a session's waiting chunks by key, and every release of them goes by capture time.
// The two chunks here sort in opposite orders, and neither hold has run out.
func TestAReleaseOfHeldAudioAndADeletionTakeTheirLocksInOneOrder(t *testing.T) {
	const month = "2026-12"
	paid := func(claim session.AllowanceClaim) func(context.Context, coverFixture, float64) error {
		return func(ctx context.Context, f coverFixture, _ float64) error {
			_, err := f.ReleasePaid(ctx, "owner", "payment", &claim, false)
			return err
		}
	}
	for name, release := range map[string]func(context.Context, coverFixture, float64) error{
		"paid":    paid(session.AllowanceClaim{Funded: true}),
		"metered": paid(session.AllowanceClaim{Seconds: 100000, Period: month}),
		"chosen by the owner": func(ctx context.Context, f coverFixture, _ float64) error {
			return f.queue.Tenant(ctx, "owner", func(sc *queue.Scope) error {
				_, err := f.ProcessHeld(ctx, sc.Admitting(), "choice", AudioPlan{Plan: "paid", PaidUntil: claimNow.Add(time.Hour).Unix(), Now: claimNow})
				return err
			})
		},
		"after a settlement": func(ctx context.Context, f coverFixture, start float64) error {
			return f.releaseCompared(ctx, "owner", month, map[session.IdempotencyKey]float64{clipKey(start): 0, clipKey(start + 60): 0})
		},
		"of a repeat": func(ctx context.Context, f coverFixture, start float64) error {
			return f.releaseCompared(ctx, "owner", month, map[session.IdempotencyKey]float64{clipKey(start): 40, clipKey(start + 60): 40})
		},
	} {
		for _, deletionFirst := range []bool{true, false} {
			t.Run(name+map[bool]string{true: "/deletion first", false: "/release first"}[deletionFirst], func(t *testing.T) {
				f := newCoverFixture(t)
				start := 1000.0
				for clipKey(start) < clipKey(start+60) {
					start++
				}
				admitRecording(t, f.Store, "owner", start, 40)
				admitRecording(t, f.Store, "owner", start+60, 40)
				f.exec("UPDATE session_chunks SET ready_at='infinity',allowance_deadline=now()+interval '1 day'")
				f.exec("INSERT INTO owner_usage(uid) VALUES ('owner') ON CONFLICT DO NOTHING")
				f.exec(`INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds)
					VALUES ('owner','claim:2026-12','2026-12','none',100000),('owner','claimat:2026-12','2026-12','none',$1)`, f.Plans.Clock.Now().Unix())
				var id string
				if err := f.pool.QueryRow(t.Context(), "SELECT min(session_id) FROM sessions HAVING count(*)=1").Scan(&id); err != nil {
					t.Fatal(err)
				}
				released := func(ctx context.Context) error { return release(ctx, f, start) }
				deleted := func(ctx context.Context) error {
					return pg.InTx(ctx, f.pool, func(tx pgx.Tx) error { return markSessionDeleted(ctx, tx, "owner", id) })
				}
				first, second := deleted, released
				if !deletionFirst {
					first, second = released, deleted
				}
				b := lockBench{Store: f.Store, t: t}
				err1, err2 := b.meet("SELECT FROM session_chunks WHERE chunk_key='"+string(clipKey(start+60))+"' FOR UPDATE", first, second)
				if err1 != nil || err2 != nil {
					t.Fatalf("first writer: %v; second writer: %v", err1, err2)
				}
				if open := f.one("SELECT count(*) FROM session_chunks WHERE state<>'failed'"); open != 0 {
					t.Fatalf("%v chunks of a deleted session are waiting for work", open)
				}
			})
		}
	}
}

// A closing recording goes from its session to the one that follows it, whose ID can sort before its own. A release
// that reopens audio in both sessions waits in the same direction.
func TestAReleaseAndAClosingSessionTakeTheirLocksInOneOrder(t *testing.T) {
	f := newCoverFixture(t)
	start := 1000.0
	for session.SuccessorID(clipKey(start).SessionID()) > clipKey(start).SessionID() {
		start++
	}
	id := clipKey(start).SessionID()
	finish := func(offset float64) {
		f.exec(`UPDATE session_chunks SET state='complete',settled_at=now(),result='{}',result_revision=1,paid=true,speech_seconds=2,
			allowance_deadline=NULL,ready_at=now() WHERE capture_start_s=$1`, start+offset)
	}
	closeOver := func(ctx context.Context, tx pgx.Tx, offset float64) error {
		return closeSession(ctx, tx, session.Session{UID: "owner", ID: id}, session.ClosedError{Keys: []session.IdempotencyKey{clipKey(start + offset)}})
	}
	for _, offset := range []float64{0, 60, 120} {
		admitRecording(t, f.Store, "owner", start+offset, 40)
	}
	f.exec("UPDATE session_chunks SET ready_at='infinity',allowance_deadline=now()+interval '2 days'")
	finish(120)
	f.exec("UPDATE sessions SET conversation_id='original',revision=1,dirty_since=now(),last_result_at=now()")
	if err := pg.InTx(t.Context(), f.pool, func(tx pgx.Tx) error { return closeOver(t.Context(), tx, 120) }); err != nil {
		t.Fatal(err)
	}
	admitRecording(t, f.Store, "owner", start+180, 40)
	finish(60)
	f.exec("UPDATE session_chunks SET ready_at='infinity',allowance_deadline=now()+interval '2 days' WHERE state='pending'")
	f.expireThrough("owner", start+200)
	if n := f.one("SELECT count(DISTINCT session_id) FROM session_chunks WHERE state='failed'"); n != 2 {
		t.Fatalf("expired audio in %v sessions", n)
	}
	released := make(chan error, 1)
	err := pg.InTx(t.Context(), f.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(t.Context(), "SELECT FROM sessions WHERE session_id=$1 FOR NO KEY UPDATE", id); err != nil {
			return err
		}
		go func() {
			_, releaseErr := f.ReleasePaid(t.Context(), "owner", "payment", &session.AllowanceClaim{Funded: true}, false)
			released <- releaseErr
		}()
		waitForRowLock(t.Context(), t, f.Store)
		return closeOver(t.Context(), tx, 60)
	})
	if releaseErr := <-released; err != nil || releaseErr != nil {
		t.Fatalf("close: %v; release: %v", err, releaseErr)
	}
	if n := f.one("SELECT count(*) FROM session_chunks WHERE state='pending' AND allowance_deadline IS NULL"); n != 2 {
		t.Fatalf("released %v of 2 chunks", n)
	}
}

// Two results of one session at the same moment, and one result reported twice.
func TestTwoSettlementsOfOneSessionBothCount(t *testing.T) {
	for name, same := range map[string]bool{"two chunks": false, "one chunk twice": true} {
		t.Run(name, func(t *testing.T) {
			withLockBench(t, func(b lockBench) {
				if err := b.upload(t.Context(), session.ExternalUpload, 100, 102); err != nil {
					t.Fatal(err)
				}
				leases, err := b.Claim(t.Context(), session.GPU, 2, 7200, time.Minute)
				if err != nil || len(leases) != 2 || leases[0].Chunk.SessionID != leases[1].Chunk.SessionID {
					t.Fatalf("claim = %v, %v", leases, err)
				}
				for _, held := range leases {
					if ok, err := b.Authorize(t.Context(), b.a, held.Chunk.Key, held.Reservation()); err != nil || !ok {
						t.Fatalf("authorize = %t, %v", ok, err)
					}
				}
				changes, second := make(chan bool, 2), leases[1]
				if same {
					second = leases[0]
				}
				settle := func(held Lease) func(context.Context) error {
					return func(ctx context.Context) error {
						changed, err := b.Settle(ctx, b.a, held.Chunk.Key, held.Reservation(),
							session.Result{Payload: json.RawMessage(`{}`), SpeechSeconds: 1, Paid: true})
						changes <- changed
						return err
					}
				}
				err1, err2 := b.race(leases[0].Chunk.SessionID, settle(leases[0]), settle(second))
				if err1 != nil || err2 != nil {
					t.Fatalf("first result: %v; second result: %v", err1, err2)
				}
				want := 2
				if same {
					want = 1
				}
				changed := 0
				for range 2 {
					if <-changes {
						changed++
					}
				}
				var revision, results, revisions, calls int
				var seconds float64
				if err := b.pool.QueryRow(t.Context(), `SELECT (SELECT revision FROM sessions),(SELECT paid_calls FROM owner_usage),
					(SELECT speech_seconds FROM owner_usage),count(result),count(DISTINCT result_revision) FROM session_chunks`).
					Scan(&revision, &calls, &seconds, &results, &revisions); err != nil {
					t.Fatal(err)
				}
				if changed != want || revision != want || calls != want || seconds != float64(want) || results != want || revisions != want {
					t.Fatalf("%d changes, revision %d, %d calls, %v s, %d results of %d revisions, want %d of each", changed, revision, calls, seconds, results, revisions, want)
				}
			})
		})
	}
}

// A replay leaves a saved reply alone while its chunk or its session is busy, takes the free one meanwhile, and
// a later pass settles the busy one, once, however many workers look.
func TestABusyReplyIsReplayedOnceByALaterPass(t *testing.T) {
	for _, table := range []string{"sessions", "session_chunks"} {
		t.Run(table, func(t *testing.T) {
			withLockBench(t, func(b lockBench) {
				if err := b.upload(t.Context(), session.ExternalUpload, 100, 5000); err != nil {
					t.Fatal(err)
				}
				var busy string
				for range 2 {
					held := b.grant()
					if _, err := b.pool.Exec(t.Context(), "UPDATE session_chunks SET route='soniox' WHERE chunk_key=$1", held.Chunk.Key); err != nil {
						t.Fatal(err)
					}
					if err := b.RecordVendorReceipt(t.Context(), b.a, held.Chunk.Key, held.Reservation(),
						session.Result{Payload: json.RawMessage(`{}`), SpeechSeconds: 1, Paid: true}); err != nil {
						t.Fatal(err)
					}
					if busy == "" {
						busy = held.Chunk.SessionID // its lease ends first, so a replay wants it first
					}
				}
				replay := func(ctx context.Context) bool {
					t.Helper()
					done, err := b.ReplayVendorReceipt(ctx, session.Soniox)
					if err != nil {
						t.Error(err)
					}
					return done
				}
				state := func(busyDone int) {
					t.Helper()
					var done, revision, calls int
					var seconds float64
					if err := b.pool.QueryRow(t.Context(), `SELECT count(*) FILTER (WHERE c.state='complete' AND c.session_id=$1),
						max(s.revision),(SELECT paid_calls FROM owner_usage),(SELECT speech_seconds FROM owner_usage)
						FROM session_chunks c JOIN sessions s USING(uid,session_id)`, busy).Scan(&done, &revision, &calls, &seconds); err != nil {
						t.Fatal(err)
					}
					if done != busyDone || revision != 1 || calls != 1+busyDone || seconds != float64(1+busyDone) {
						t.Fatalf("busy reply settled %d times, revision %d, %d calls, %v s", done, revision, calls, seconds)
					}
				}
				b.whileHeld("SELECT FROM "+table+" WHERE session_id='"+busy+"' FOR NO KEY UPDATE", func(ctx context.Context) {
					if !replay(ctx) || replay(ctx) {
						t.Error("the pass did not take the free reply alone")
					}
				})
				state(0)
				found := make(chan bool, 3)
				for range cap(found) {
					go func() { found <- replay(t.Context()) }()
				}
				taken := 0
				for range cap(found) {
					if <-found {
						taken++
					}
				}
				if taken != 1 || replay(t.Context()) {
					t.Fatalf("%d workers settled the reply", taken)
				}
				state(1)
			})
		})
	}
}

// A chunk whose last vendor claim ended before its grant waits for a new upload. A release does not start it again:
// it has no attempts left, and its copy may be what stops the workers.
func TestAReleaseLeavesAChunkWithoutAttemptsToANewUpload(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	f.exec("UPDATE session_chunks SET route='modulate',allowance_deadline=NULL,ready_at=now()")
	for range DefaultMaxAttempts {
		leases, err := f.Claim(t.Context(), session.Modulate, 1, 7200, time.Minute)
		if err != nil || len(leases) != 1 {
			t.Fatalf("claim: %v %v", leases, err)
		}
		f.exec("UPDATE session_chunks SET lease_until=now()-interval '1 second'")
	}
	if leases, err := f.Claim(t.Context(), session.Modulate, 1, 7200, time.Minute); err != nil || len(leases) != 0 {
		t.Fatalf("claim without attempts: %v %v", leases, err)
	}
	if got := f.release("payment", session.AllowanceClaim{Funded: true}, false); got.Chunks != 0 {
		t.Fatalf("released %+v", got)
	}
	waitingFor(t, f.Store, "owner", map[string]float64{})
	f.SecondTranscriber = true
	if err := f.queue.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
		again, _, err := f.Reopenable(t.Context(), sc.Admitting(), clipKey(1000))
		if err == nil && !again {
			err = errors.New("a new upload is refused")
		}
		return err
	}); err != nil {
		t.Fatal(err)
	}
}
