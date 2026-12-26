package sessionstore

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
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

// granted admits, claims and authorizes the chunk at 100.
func (b lockBench) granted(kind session.Kind) Lease {
	b.t.Helper()
	if err := b.upload(b.t.Context(), kind, 100); err != nil {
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

func (b lockBench) settled() {
	b.t.Helper()
	var chunks, sessions int
	var seconds float64
	if err := b.pool.QueryRow(b.t.Context(), `SELECT (SELECT count(*) FROM session_chunks WHERE state='complete' AND result_revision>0),
		(SELECT count(*) FROM sessions WHERE revision>0),(SELECT speech_seconds FROM owner_usage)`).Scan(&chunks, &sessions, &seconds); err != nil {
		b.t.Fatal(err)
	}
	if chunks != 1 || sessions != 1 || seconds != 1 {
		b.t.Fatalf("settled %d chunks in %d sessions for %v s, want 1 of each", chunks, sessions, seconds)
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
			held := b.granted(session.ExternalUpload)
			return b.race(held.Chunk.SessionID, upload(b, session.ExternalUpload, fresh), settle(b, held))
		},
		"an upload repeats a settling chunk after a new one": func(b lockBench) (error, error) {
			held := b.granted(session.ExternalUpload)
			return b.race(held.Chunk.SessionID, upload(b, session.ExternalUpload, fresh, old), settle(b, held))
		},
		"an upload repeats a settling chunk before a new one": func(b lockBench) (error, error) {
			held := b.granted(session.ExternalUpload)
			return b.race(held.Chunk.SessionID, settle(b, held), upload(b, session.ExternalUpload, old, fresh))
		},
		"a recording repeats a settling chunk of another session": func(b lockBench) (error, error) {
			held := b.granted(session.WAL)
			return b.race(held.Chunk.SessionID, settle(b, held), upload(b, session.WAL, far, old))
		},
	} {
		t.Run(name, func(t *testing.T) {
			withLockBench(t, func(b lockBench) {
				first, second := run(b)
				if first != nil || second != nil {
					t.Fatalf("first writer: %v; second writer: %v", first, second)
				}
				b.settled()
			})
		})
	}
}

// Silence advances a recording's session too, so it takes the session before the chunk as words do.
func TestTheSilenceOfARecordingAndAnUploadTakeTheirLocksInOneOrder(t *testing.T) {
	withLockBench(t, func(b lockBench) {
		held := b.granted(session.ExternalUpload)
		if _, err := b.pool.Exec(t.Context(), "UPDATE session_chunks SET kind='native_record'"); err != nil {
			t.Fatal(err)
		}
		uploaded, settled := b.race(held.Chunk.SessionID, func(ctx context.Context) error {
			return b.upload(ctx, session.ExternalUpload, 102)
		}, func(ctx context.Context) error {
			_, err := b.Settle(ctx, b.a, held.Chunk.Key, held.Reservation(), session.Result{Paid: true})
			return err
		})
		if uploaded != nil || settled != nil {
			t.Fatalf("upload: %v; silence: %v", uploaded, settled)
		}
		var advanced bool
		if err := b.pool.QueryRow(t.Context(), `SELECT state='complete' AND result_revision>0 FROM session_chunks WHERE chunk_key=$1`,
			held.Chunk.Key).Scan(&advanced); err != nil || !advanced {
			t.Fatalf("advanced = %t, %v", advanced, err)
		}
	})
}

func TestSavedAudioAndARepeatedUploadTakeTheirLocksInOneOrder(t *testing.T) {
	withLockBench(t, func(b lockBench) {
		held := b.granted(session.ExternalUpload)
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
		held := b.granted(session.ExternalUpload)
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
		b.settled()
	})
}

type matchingWriter struct{ session.ConversationWriter }

func (matchingWriter) MatchDevice(context.Context, queue.Admitting, session.Session) (string, error) {
	return "live", nil
}

// firstPublication saves its device match on the session's first chunk and then marks the session.
func (b lockBench) firstPublication(id string) func(context.Context) error {
	return func(ctx context.Context) error {
		row := session.Session{UID: "owner", ID: id, Kind: session.ExternalUpload}
		row.Metadata.ClientDeviceID = "ios_12345678"
		_, err := b.markInitialization(ctx, b.a, &row, matchingWriter{}, false)
		return err
	}
}

func TestAFirstPublicationAndASettleTakeTheirLocksInOneOrder(t *testing.T) {
	withLockBench(t, func(b lockBench) {
		held := b.granted(session.ExternalUpload)
		settled, marked := b.race(held.Chunk.SessionID, func(ctx context.Context) error { return b.settleWords(ctx, held) },
			b.firstPublication(held.Chunk.SessionID))
		if settled != nil || marked != nil {
			t.Fatalf("settle: %v; first publication: %v", settled, marked)
		}
		b.settled()
	})
}

// The phone sends a failed first chunk again while the words of a later one are first published.
func TestAFirstPublicationAndAReopenedChunkTakeTheirLocksInOneOrder(t *testing.T) {
	for name, failed := range map[string]string{
		"the GPU failed": "settled_at=NULL",
		"the hold ended": "settled_at=now(),allowance_deadline=now()-interval '1 hour'",
	} {
		t.Run(name, func(t *testing.T) {
			withLockBench(t, func(b lockBench) {
				b.SecondTranscriber = true
				held := b.granted(session.ExternalUpload)
				if _, err := b.pool.Exec(t.Context(), `UPDATE session_chunks SET state='failed',authorized_at=NULL,reservation=NULL,reserved_at=NULL,lease_until=NULL,`+failed); err != nil {
					t.Fatal(err)
				}
				marked, sent := b.race(held.Chunk.SessionID, b.firstPublication(held.Chunk.SessionID),
					func(ctx context.Context) error { return b.upload(ctx, session.ExternalUpload, 100) })
				var state string
				if err := b.pool.QueryRow(t.Context(), "SELECT state FROM session_chunks").Scan(&state); err != nil {
					t.Fatal(err)
				}
				if marked != nil || sent != nil || state != "pending" {
					t.Fatalf("first publication: %v; upload: %v; chunk %s", marked, sent, state)
				}
			})
		})
	}
}

// The cleanup of a deleted session holds its chunks and wants the session last.
func TestAFirstPublicationLeavesADeletedSessionToItsCleanup(t *testing.T) {
	withLockBench(t, func(b lockBench) {
		id := b.granted(session.ExternalUpload).Chunk.SessionID
		if _, err := b.pool.Exec(t.Context(), "UPDATE sessions SET deleted_at=now()"); err != nil {
			t.Fatal(err)
		}
		if err := pg.InTx(t.Context(), b.pool, func(tx pgx.Tx) error {
			if _, err := tx.Exec(t.Context(), "DELETE FROM session_chunks"); err != nil {
				return err
			}
			limited, cancel := context.WithTimeout(t.Context(), 5*time.Second)
			defer cancel()
			if err := b.firstPublication(id)(limited); err != nil {
				t.Errorf("first publication: %v", err)
			}
			_, err := tx.Exec(t.Context(), "DELETE FROM sessions")
			return err
		}); err != nil {
			t.Fatal(err)
		}
	})
}

// The lease runs out while its settle waits for the session. The sweep must leave the chunk to it.
func TestAWaitingSettleKeepsItsResultWhenTheLeaseEnds(t *testing.T) {
	withLockBench(t, func(b lockBench) {
		held := b.granted(session.ExternalUpload)
		settled, expired := b.race(held.Chunk.SessionID, func(ctx context.Context) error { return b.settleWords(ctx, held) },
			func(ctx context.Context) error {
				if _, err := b.pool.Exec(ctx, "UPDATE session_chunks SET lease_until=now()-interval '1 second'"); err != nil {
					return err
				}
				return b.ExpireAuthorized(ctx, 3)
			})
		if settled != nil || expired != nil {
			t.Fatalf("settle: %v; expiry: %v", settled, expired)
		}
		b.settled()
	})
}

// A phone retry reopens a chunk of a session whose audio save is running.
func TestSavedAudioAndAPhoneRetryTakeTheirLocksInOneOrder(t *testing.T) {
	withLockBench(t, func(b lockBench) {
		held := b.granted(session.ExternalUpload)
		if err := b.settleWords(t.Context(), held); err != nil {
			t.Fatal(err)
		}
		if err := b.upload(t.Context(), session.ExternalUpload, 102); err != nil {
			t.Fatal(err)
		}
		keys := []session.IdempotencyKey{b.chunk(100).Key, b.chunk(102).Key}
		handle := session.UploadHandle(keys)
		content := string(b.chunk(100).Key)
		for _, q := range []string{
			`UPDATE sessions SET flushed=revision,dirty_since=NULL`,
			`UPDATE session_chunks SET state='failed',route='gpu',attempts=1,settled_at=NULL,authorized_at=NULL,reservation=NULL,lease_until=NULL WHERE capture_start_s=102`,
			`UPDATE session_chunks SET upload_ids=ARRAY['` + handle + `'],metadata=COALESCE(metadata,'{}'::jsonb)-'free_period'-'free_reserved'||'{"engine_epoch":2,"privacy_generation":1}'::jsonb`,
			`INSERT INTO session_external_receipts(uid,content_id,epoch,handle,keys,committed) SELECT 'owner','` + content + `',2,'` + handle + `',array_agg(chunk_key ORDER BY chunk_key),true FROM session_chunks`,
		} {
			if _, err := b.pool.Exec(t.Context(), q); err != nil {
				t.Fatal(err)
			}
		}
		// The first read of the retry must pass before the race, so hold only the second one.
		staged, goOn := make(chan struct{}), make(chan struct{})
		result := make(chan error, 1)
		go func() {
			result <- b.RetryMissing(t.Context(), b.a, content, handle, "", 2, 1, keys,
				func(queue.Admitting, session.Session) error { return nil },
				func(queue.Admitting, session.IdempotencyKey) (session.ObjectRef, error) {
					close(staged)
					<-goOn
					return session.ObjectRef{URI: "gs://test/b", Generation: 8}, nil
				})
		}()
		select {
		case <-staged:
		case err := <-result:
			t.Fatalf("retry ended early: %v", err)
		}
		saved, retried := b.race(held.Chunk.SessionID, func(ctx context.Context) error {
			return b.SettleAudio(ctx, b.a, held.Chunk.SessionID, map[string][]string{"saved": {string(held.Chunk.Key)}}, true, time.Now())
		}, func(context.Context) error { close(goOn); return <-result })
		if saved != nil || retried != nil {
			t.Fatalf("saved audio: %v; phone retry: %v", saved, retried)
		}
		var state, route string
		if err := b.pool.QueryRow(t.Context(), `SELECT state,route FROM session_chunks WHERE capture_start_s=102 AND object_generation=8`).Scan(&state, &route); err != nil || state != "pending" || route != "modulate" {
			t.Fatal(state, route, err)
		}
	})
}

// A cleanup removes chunk after chunk under the owner's privacy lock while another recording settles, or while the
// owner's usage is read and one of their files turns out to repeat a live recording.
func TestAMonthlyCorrectionLeavesTheOwnerToACleanup(t *testing.T) {
	for name, correct := range map[string]func(context.Context, lockBench) error{
		"after a settle": func(ctx context.Context, b lockBench) error {
			var err error
			b.observeReleaseFailed = func() { err = queue.ErrState }
			b.releaseSettled(ctx, b.a, "2026-12")
			return err
		},
		"for a repeat": func(ctx context.Context, b lockBench) error {
			_, err := b.decideSpeech(ctx, "owner", dueFile{key: b.chunk(102).Key, period: "2026-12"}, 1)
			if errors.Is(err, pgx.ErrNoRows) {
				return nil // The cleanup removed the file.
			}
			return err
		},
	} {
		t.Run(name, func(t *testing.T) {
			withLockBench(t, func(b lockBench) { b.correctBesideACleanup(func(ctx context.Context) error { return correct(ctx, b) }) })
		})
	}
}

func (b lockBench) correctBesideACleanup(correct func(context.Context) error) {
	t := b.t
	t.Helper()
	if err := b.upload(t.Context(), session.ExternalUpload, 100, 102); err != nil {
		t.Fatal(err)
	}
	// The first chunk is still waiting. The second one is finished and not yet accounted.
	for _, q := range []string{
		`UPDATE session_chunks SET metadata=COALESCE(metadata,'{}'::jsonb)||'{"free_period":"2026-12","free_reserved":1}'::jsonb`,
		`UPDATE session_chunks SET state='complete',settled_at=now(),speech_seconds=0,paid=true
			WHERE chunk_key=(SELECT max(chunk_key) FROM session_chunks)`,
		`INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds) VALUES ('owner','monthly:2026-12','2026-12','none',2)`,
	} {
		if _, err := b.pool.Exec(t.Context(), q); err != nil {
			t.Fatal(err)
		}
	}
	b.Plans.Clock = clock.Fixed{T: time.Date(2026, 12, 22, 15, 0, 0, 0, time.UTC)}
	if err := pg.InTx(t.Context(), b.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(t.Context(), "SELECT pg_advisory_xact_lock("+pg.SessionPrivacyLockKey+")", "owner"); err != nil {
			return err
		}
		for _, q := range []string{
			`DELETE FROM session_chunks WHERE chunk_key=(SELECT min(chunk_key) FROM session_chunks)`,
			`UPDATE session_audio_reservations SET seconds=seconds-1 WHERE request_key='monthly:2026-12'`,
		} {
			if _, err := tx.Exec(t.Context(), q); err != nil {
				return err
			}
		}
		limited, cancel := context.WithTimeout(t.Context(), 5*time.Second)
		defer cancel()
		if err := correct(limited); !errors.Is(err, queue.ErrState) || limited.Err() != nil {
			t.Errorf("the correction did not leave the owner to the cleanup: %v", err)
		}
		if _, err := tx.Exec(t.Context(), `DELETE FROM session_chunks`); err != nil {
			return err
		}
		_, err := tx.Exec(t.Context(), `UPDATE session_audio_reservations SET seconds=seconds-1 WHERE request_key='monthly:2026-12'`)
		return err
	}); err != nil {
		t.Fatalf("cleanup: %v", err)
	}
	if err := correct(t.Context()); err != nil {
		t.Fatalf("the correction still leaves the owner to a cleanup that ended: %v", err)
	}
}
