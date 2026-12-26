package sessionstore

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// whileHeld runs do while another transaction holds the rows of a query.
func (b lockBench) whileHeld(query string, do func(context.Context)) {
	b.t.Helper()
	ctx, cancel := context.WithTimeout(b.t.Context(), 5*time.Second)
	defer cancel()
	holder, err := b.pool.Begin(ctx)
	if err != nil {
		b.t.Fatal(err)
	}
	defer func() {
		if undo := holder.Rollback(context.WithoutCancel(ctx)); undo != nil {
			b.t.Error(undo)
		}
	}()
	if tag, err := holder.Exec(ctx, query); err != nil || tag.RowsAffected() == 0 {
		b.t.Fatalf("held %d rows: %v", tag.RowsAffected(), err)
	}
	do(ctx)
}

// free reports whether nobody holds the rows of a query.
func (b lockBench) free(ctx context.Context, query string, args ...any) bool {
	b.t.Helper()
	tag, err := b.pool.Exec(ctx, query+" FOR UPDATE NOWAIT", args...)
	var held *pgconn.PgError
	if errors.As(err, &held) && held.Code == "55P03" {
		return false
	}
	if err != nil || tag.RowsAffected() == 0 {
		b.t.Fatalf("%s: %d rows, %v", query, tag.RowsAffected(), err)
	}
	return true
}

// inTx runs do in a transaction that is undone.
func (b lockBench) inTx(ctx context.Context, do func(pgx.Tx) error) error {
	tx, err := b.pool.Begin(ctx)
	if err != nil {
		return err
	}
	return errors.Join(do(tx), tx.Rollback(context.WithoutCancel(ctx)))
}

// An answer waits for its session, deleted or not, and holds no chunk while it waits. A failure waits for none.
func TestAnAnswerLocksItsSessionAndReadsTheDeletion(t *testing.T) {
	for name, c := range map[string]struct {
		change, token string
		locks, gone   bool
	}{
		"an answer":           {locks: true},
		"a deleted recording": {change: "UPDATE sessions SET deleted_at=now()", locks: true, gone: true},
		"a deletion notice":   {change: "INSERT INTO session_privacy_purges(uid,conversation_id) SELECT uid,session_id FROM sessions", locks: true, gone: true},
		"another's deletion":  {change: "INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ('owner','other')", locks: true},
		"an ended claim":      {token: "0"},
		"a settled chunk":     {change: "UPDATE session_chunks SET state='complete',lease_until=NULL,settled_at=now()"},
	} {
		t.Run(name, func(t *testing.T) {
			withLockBench(t, func(b lockBench) {
				held := b.granted(session.ExternalUpload)
				if c.token == "" {
					c.token = held.Reservation()
				}
				if c.change != "" {
					if _, err := b.pool.Exec(t.Context(), c.change); err != nil {
						t.Fatal(err)
					}
				}
				if err := b.inTx(t.Context(), func(tx pgx.Tx) error {
					gone, err := lockSettling(t.Context(), tx, "owner", held.Chunk.Key, c.token)
					if err != nil {
						return err
					}
					if !b.free(t.Context(), "SELECT FROM session_chunks") {
						t.Error("the answer holds its chunk")
					}
					if locks := !b.free(t.Context(), "SELECT FROM sessions"); locks != c.locks || gone != c.gone {
						t.Errorf("session held = %t, deleted = %t; want %t, %t", locks, gone, c.locks, c.gone)
					}
					return nil
				}); err != nil {
					t.Fatal(err)
				}
			})
		})
	}
	withLockBench(t, func(b lockBench) {
		held := b.granted(session.ExternalUpload)
		b.whileHeld("SELECT FROM sessions FOR NO KEY UPDATE", func(ctx context.Context) {
			if changed, err := b.Settle(ctx, b.a, held.Chunk.Key, held.Reservation(), session.Result{Paid: true, Failed: true}); err != nil || !changed {
				t.Errorf("a failure waits for a busy session: %t, %v", changed, err)
			}
		})
	})
}

// A chunk that moves to the next recording while its answer waits takes the answer along: that recording's lock and
// that recording's deletion count.
func TestAnAnswerFollowsAChunkThatMoves(t *testing.T) {
	withLockBench(t, func(b lockBench) {
		held := b.granted(session.ExternalUpload)
		ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
		defer cancel()
		moving, err := b.pool.Begin(ctx)
		if err != nil {
			t.Fatal(err)
		}
		if _, err = moving.Exec(ctx, `SELECT FROM sessions FOR NO KEY UPDATE;
			INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,kind,deleted_at) SELECT uid,'next',capture_start_s,capture_end_s,kind,now() FROM sessions;
			UPDATE session_chunks SET session_id='next'`); err != nil {
			t.Fatal(err)
		}
		done := make(chan error, 1)
		go func() {
			done <- b.inTx(ctx, func(tx pgx.Tx) error {
				gone, lockErr := lockSettling(ctx, tx, "owner", held.Chunk.Key, held.Reservation())
				if lockErr == nil && (!gone || b.free(ctx, "SELECT FROM sessions WHERE session_id='next'")) {
					lockErr = errors.New("the next recording is not held, or its deletion was not read")
				}
				return lockErr
			})
		}()
		b.waiting(ctx, 1)
		if err = moving.Commit(ctx); err != nil {
			t.Fatal(err)
		}
		if err = <-done; err != nil {
			t.Fatal(err)
		}
	})
}

// Two transactions that take several rows of one table take them in the same order, even when the table
// holds them in the opposite one and no index is used.
func TestRowsOfOneTableAreLockedInOrder(t *testing.T) {
	const near, far = 2, 5000
	for name, c := range map[string]struct {
		step    float64 // Far chunks have a session each, near ones share one.
		query   string
		lock    func(context.Context, pgx.Tx, []string) error
		prepare string
	}{
		"sessions of reopened chunks": {far, "SELECT FROM sessions WHERE session_id=$1", func(ctx context.Context, tx pgx.Tx, keys []string) error {
			var all []session.IdempotencyKey
			for _, key := range keys {
				all = append(all, session.IdempotencyKey(key))
			}
			return lockSessionsOf(ctx, tx, "owner", all)
		}, ""},
		"chunks of a repeated upload": {near, "SELECT FROM session_chunks WHERE chunk_key=$1", func(ctx context.Context, tx pgx.Tx, keys []string) error {
			return attachUpload(ctx, tx, "owner", "another", keys, session.UploadDetails{Files: 1})
		}, ""},
		"chunks of a deleted session": {near, "SELECT FROM session_chunks WHERE chunk_key=$1", func(ctx context.Context, tx pgx.Tx, _ []string) error {
			var id string
			if err := tx.QueryRow(ctx, "SELECT session_id FROM sessions").Scan(&id); err != nil {
				return err
			}
			return markSessionDeleted(ctx, tx, "owner", id)
		}, ""},
		"held chunks of a release": {near, "SELECT FROM session_chunks WHERE chunk_key=$1", func(ctx context.Context, tx pgx.Tx, _ []string) error {
			return lockHeld(ctx, tx, "owner")
		}, "UPDATE session_chunks SET ready_at='infinity',allowance_deadline=now()+interval '1 day'"},
		"held chunks the owner releases": {near, "SELECT FROM session_chunks WHERE chunk_key=$1", func(ctx context.Context, tx pgx.Tx, _ []string) error {
			_, _, err := releaseChosen(ctx, tx, "owner", "choice", AudioPlan{Plan: "paid", PaidUntil: claimNow.Add(time.Hour).Unix(), Now: claimNow}, 0, 0)
			return err
		}, "UPDATE session_chunks SET ready_at='infinity',allowance_deadline=now()+interval '1 day'"},
		"chunks of a closing session": {near, "SELECT FROM session_chunks WHERE chunk_key=$1", func(ctx context.Context, tx pgx.Tx, keys []string) error {
			var id string
			if err := tx.QueryRow(ctx, "SELECT session_id FROM sessions").Scan(&id); err != nil {
				return err
			}
			var all []session.IdempotencyKey
			for _, key := range keys {
				all = append(all, session.IdempotencyKey(key))
			}
			return closeSession(ctx, tx, session.Session{UID: "owner", ID: id}, session.ClosedError{BlockedRetries: all[:3], Keys: all[3:]})
		}, "UPDATE session_chunks SET metadata=COALESCE(metadata,'{}'::jsonb)||'{\"phone_retry\":true}'"},
		"claimed chunks that go back": {near, "SELECT FROM session_chunks WHERE chunk_key=$1", func(ctx context.Context, tx pgx.Tx, keys []string) error {
			tag, err := tx.Exec(ctx, holdGPUSQL, "owner", keys, slices.Repeat([]string{"1"}, len(keys)), 0)
			if err == nil && tag.RowsAffected() != int64(len(keys)) {
				err = fmt.Errorf("%d of %d chunks went back", tag.RowsAffected(), len(keys))
			}
			return err
		}, "UPDATE session_chunks SET route='gpu',state='reserved',attempts=1,reservation='1',reserved_at=now(),lease_until=now()+interval '1 minute'"},
		"chunks of a save": {near, "SELECT FROM session_chunks WHERE chunk_key=$1", func(ctx context.Context, tx pgx.Tx, keys []string) error {
			return lockChunks(ctx, tx, "owner", chunkKeys(map[string][]string{"saved": keys[:3], "failed": keys[3:]}))
		}, ""},
		"chunks a month is corrected for": {near, "SELECT FROM session_chunks WHERE chunk_key=$1", func(ctx context.Context, tx pgx.Tx, _ []string) error {
			_, err := tx.Exec(ctx, settleReservedSQL, "owner", claimMonth, grantKey+claimMonth)
			return err
		}, "UPDATE session_chunks SET state='complete',settled_at=now(),metadata='{\"free_period\":\"" + claimMonth + "\",\"free_reserved\":1}'"},
	} {
		t.Run(name, func(t *testing.T) {
			withLockBench(t, func(b lockBench) {
				id := func(start float64) string {
					if c.step == far {
						return b.chunk(start).Key.SessionID()
					}
					return string(b.chunk(start).Key)
				}
				var starts []float64
				for i := range 6 {
					starts = append(starts, 100+c.step*float64(i))
				}
				slices.SortFunc(starts, func(x, y float64) int {
					if id(x) > id(y) {
						return -1
					}
					return 1
				})
				var keys []string
				for _, start := range starts {
					if err := b.upload(t.Context(), session.ExternalUpload, start); err != nil {
						t.Fatal(err)
					}
					keys = append(keys, string(b.chunk(start).Key))
				}
				if c.prepare != "" {
					if _, err := b.pool.Exec(t.Context(), c.prepare); err != nil {
						t.Fatal(err)
					}
				}
				last := len(starts) - 1
				lowest, err := b.pool.Begin(t.Context())
				if err != nil {
					t.Fatal(err)
				}
				if tag, err := lowest.Exec(t.Context(), c.query+" FOR UPDATE", id(starts[last])); err != nil || tag.RowsAffected() != 1 {
					t.Fatal(tag, err)
				}
				done := make(chan error, 1)
				go func() {
					done <- b.inTx(t.Context(), func(tx pgx.Tx) error {
						if _, err := tx.Exec(t.Context(), `SET LOCAL enable_indexscan=off; SET LOCAL enable_indexonlyscan=off;
							SET LOCAL enable_bitmapscan=off`); err != nil {
							return err
						}
						return c.lock(t.Context(), tx, keys)
					})
				}()
				b.waiting(t.Context(), 1)
				for _, start := range starts[:last] {
					if !b.free(t.Context(), c.query, id(start)) {
						t.Error("a later row is held while the first one is waited for")
					}
				}
				if err := errors.Join(lowest.Rollback(t.Context()), <-done); err != nil {
					t.Fatal(err)
				}
			})
		})
	}
}

// A sweep over the chunks of all owners leaves a busy one to its next pass, whichever of the two rows is held.
func TestASweepPassesOverABusyChunk(t *testing.T) {
	reply := session.Result{Payload: json.RawMessage(`{}`), SpeechSeconds: 1, Paid: true}
	for name, c := range map[string]struct {
		prepare, state string
		replied        bool
		held           []string
		sweep          func(context.Context, lockBench) error
	}{
		"a saved reply": {"UPDATE session_chunks SET route='soniox'", "complete", true, []string{"sessions", "session_chunks"},
			func(ctx context.Context, b lockBench) error {
				_, err := b.ReplayVendorReceipt(ctx, session.Soniox)
				return err
			}},
		"an ended grant": {"UPDATE session_chunks SET lease_until=now()-interval '1 second',attempts=3", "failed", false, []string{"sessions", "session_chunks"},
			func(ctx context.Context, b lockBench) error { return b.ExpireAuthorized(ctx, 3) }},
		"an ended claim": {"UPDATE session_chunks SET lease_until=now()-interval '1 second',attempts=3,authorized_at=NULL", "failed", false, []string{"session_chunks"},
			func(ctx context.Context, b lockBench) error {
				_, err := b.Claim(ctx, session.GPU, 1, 7200, time.Minute)
				return err
			}},
		"an ended hold": {"UPDATE session_chunks SET state='pending',authorized_at=NULL,reservation=NULL,reserved_at=NULL,lease_until=NULL,ready_at='infinity',allowance_deadline=now()", "failed", false, []string{"session_chunks"},
			func(ctx context.Context, b lockBench) error {
				_, err := b.Claim(ctx, session.GPU, 1, 7200, time.Minute)
				return err
			}},
		"a chunk out of attempts": {"UPDATE session_chunks SET state='pending',authorized_at=NULL,reservation=NULL,reserved_at=NULL,lease_until=NULL,attempts=3", "failed", false, []string{"session_chunks"},
			func(ctx context.Context, b lockBench) error {
				_, err := b.Claim(ctx, session.GPU, 1, 7200, time.Minute)
				return err
			}},
	} {
		t.Run(name, func(t *testing.T) {
			withLockBench(t, func(b lockBench) {
				held := b.granted(session.ExternalUpload)
				if _, err := b.pool.Exec(t.Context(), c.prepare); err != nil {
					t.Fatal(err)
				}
				if c.replied {
					if err := b.RecordVendorReceipt(t.Context(), b.a, held.Chunk.Key, held.Reservation(), reply); err != nil {
						t.Fatal(err)
					}
				}
				state := func() (now string) {
					if err := b.pool.QueryRow(t.Context(), "SELECT state FROM session_chunks").Scan(&now); err != nil {
						t.Fatal(err)
					}
					return now
				}
				before := state()
				for _, table := range c.held {
					b.whileHeld("SELECT FROM "+table+" FOR NO KEY UPDATE", func(ctx context.Context) {
						if err := c.sweep(ctx, b); err != nil {
							t.Errorf("the sweep waited for the row in %s: %v", table, err)
						}
					})
					if now := state(); now != before {
						t.Fatalf("the sweep left a busy chunk %s", now)
					}
				}
				if err := c.sweep(t.Context(), b); err != nil || state() != c.state {
					t.Fatalf("the next pass left the chunk %s: %v", state(), err)
				}
			})
		})
	}
}

// Writers that give way to a cleanup do not give way to each other.
func TestTwoWritersShareAnOwner(t *testing.T) {
	withLockBench(t, func(b lockBench) {
		if err := b.inTx(t.Context(), func(one pgx.Tx) error {
			return b.inTx(t.Context(), func(two pgx.Tx) error {
				return errors.Join(leaveToCleanup(t.Context(), one, "owner"), leaveToCleanup(t.Context(), two, "owner"))
			})
		}); err != nil {
			t.Fatal(err)
		}
	})
}

// An upload that waits for the session of a repeated chunk has not written the owner's accounting yet.
func TestAWaitingUploadHoldsNoAccounting(t *testing.T) {
	withLockBench(t, func(b lockBench) {
		limited := session.AllowanceClaim{Seconds: 10000, Period: claimMonth}
		if err := b.uploadUnder(t.Context(), session.WAL, limited, 100); err != nil {
			t.Fatal(err)
		}
		id := b.grant().Chunk.SessionID
		done := make(chan error, 1)
		b.whileHeld("SELECT FROM sessions WHERE session_id='"+id+"' FOR NO KEY UPDATE", func(ctx context.Context) {
			go func() { done <- b.uploadUnder(t.Context(), session.WAL, limited, 5000, 100) }()
			b.waiting(ctx, 1)
			if !b.free(ctx, "SELECT FROM session_audio_reservations") {
				t.Error("the upload holds the owner's accounting")
			}
		})
		if err := <-done; err != nil {
			t.Fatal(err)
		}
	})
}

// A report under an ended claim is refused even when the next claim settled the chunk in the same way.
func TestAnEndedClaimCannotRepeatAnotherOnesResult(t *testing.T) {
	withLockBench(t, func(b lockBench) {
		ended := b.granted(session.ExternalUpload)
		if _, err := b.pool.Exec(t.Context(), `UPDATE session_chunks SET state='pending',authorized_at=NULL,reservation=NULL,
			reserved_at=NULL,lease_until=NULL,ready_at=now()`); err != nil {
			t.Fatal(err)
		}
		if err := b.settleWords(t.Context(), b.grant()); err != nil {
			t.Fatal(err)
		}
		if err := b.settleWords(t.Context(), ended); !errors.Is(err, session.ErrLease) {
			t.Fatalf("report under an ended claim: %v", err)
		}
		b.settled()
	})
}

// A chunk names each upload that carries it once, however often that upload is sent.
func TestARepeatedUploadIsAttachedOnce(t *testing.T) {
	withLockBench(t, func(b lockBench) {
		for _, starts := range [][]float64{{100}, {100}, {100, 102}, {100, 102}} {
			if err := b.upload(t.Context(), session.ExternalUpload, starts...); err != nil {
				t.Fatal(err)
			}
		}
		var first, second int
		if err := b.pool.QueryRow(t.Context(), `SELECT (SELECT cardinality(upload_ids) FROM session_chunks WHERE capture_start_s=100),
			(SELECT cardinality(upload_ids) FROM session_chunks WHERE capture_start_s=102)`).Scan(&first, &second); err != nil {
			t.Fatal(err)
		}
		if first != 2 || second != 1 {
			t.Fatalf("the chunks name %d and %d uploads, want 2 and 1", first, second)
		}
	})
}
