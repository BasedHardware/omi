package sessionstore

import (
	"context"
	"crypto/sha256"
	"errors"
	"os"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func testStore(t *testing.T) (*Store, *queue.Store) {
	t.Helper()
	h := queuetest.Open(t, queuetest.Policy())
	pool, poolErr := pgxpool.New(t.Context(), h.URL)
	if poolErr != nil {
		t.Fatal(poolErr)
	}
	t.Cleanup(pool.Close)
	s := New(pool, h.Store)
	if err := s.Migrate(t.Context()); err != nil {
		t.Fatal(err)
	}
	if err := s.Migrate(t.Context()); err != nil {
		t.Fatal(err)
	}
	if err := s.Ready(t.Context()); err == nil || !strings.Contains(err.Error(), "sessionprivacy.Migrate") {
		t.Fatalf("missing publication dependency: %v", err)
	}
	for _, file := range []string{"002_privacy.sql", "004_purge.sql", "005_refused_staging.sql", "008_purge_wait.sql"} {
		raw, err := os.ReadFile("../sessionprivacy/migrations/" + file)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := pool.Exec(t.Context(), string(raw)); err != nil {
			t.Fatal(err)
		}
	}
	return s, h.Store
}

func TestAdmitIdempotentAndOwnerScoped(t *testing.T) {
	s, q := testStore(t)
	in := session.Chunk{UID: "owner", Key: session.Key("owner", 100, sha256.Sum256([]byte("clip"))),
		CaptureStart: 100, CaptureEnd: 101, State: session.Pending, Route: session.GPU,
		Object: session.ObjectRef{URI: "gs://test/a", Generation: 1764313201234567}}
	var g sync.WaitGroup
	for range 4 {
		g.Go(func() {
			err := q.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
				row, _, err := s.Admit(t.Context(), sc.Admitting(), in)
				if err == nil && (row.Key != in.Key || row.SessionID == "" || row.Object != in.Object) {
					t.Errorf("unexpected row: %+v", row)
				}
				return err
			})
			if err != nil {
				t.Error(err)
			}
		})
	}
	g.Wait()
	err := q.Tenant(t.Context(), "other", func(sc *queue.Scope) error {
		if _, err := s.Lookup(t.Context(), sc.Admitting(), in.Key); !errors.Is(err, session.ErrAbsent) {
			t.Errorf("foreign lookup: %v", err)
		}
		if _, _, err := s.Admit(t.Context(), sc.Admitting(), in); !errors.Is(err, session.ErrInvalid) {
			t.Errorf("foreign admission: %v", err)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	var chunks, sessions int
	err = s.pool.QueryRow(t.Context(), "SELECT (SELECT count(*) FROM session_chunks),(SELECT count(*) FROM sessions)").Scan(&chunks, &sessions)
	if err != nil || chunks != 1 || sessions != 1 {
		t.Fatalf("rows: %d %d %v", chunks, sessions, err)
	}
}

func TestSilentIntakeRecordsWithoutCreatingSession(t *testing.T) {
	s, q := testStore(t)
	intake := session.Intake{Queue: q, Store: s}
	audio := session.Audio{Bytes: []byte("quiet"), CaptureStart: 100, Duration: 1, Silent: true}
	first, inserted, err := intake.Admit(t.Context(), "quiet-owner", audio)
	if err != nil || !inserted || first.State != session.Silent || first.SessionID != "" {
		t.Fatalf("first: %+v %t %v", first, inserted, err)
	}
	retry, inserted, err := intake.Admit(t.Context(), "quiet-owner", audio)
	if err != nil || inserted || retry.Key != first.Key || !retry.ReceivedAt.Equal(first.ReceivedAt) {
		t.Fatalf("retry: %+v %t %v", retry, inserted, err)
	}
}

func TestSealRejectsLateAppendAtPriorEpoch(t *testing.T) {
	s, q := testStore(t)
	const uid = "sealing-owner"
	in := session.Chunk{UID: uid, Key: session.Key(uid, 100, sha256.Sum256([]byte("clip"))),
		CaptureStart: 100, CaptureEnd: 101, State: session.Silent}
	checked := make(chan struct{})
	resume := make(chan struct{})
	outcome := make(chan error, 1)
	go func() {
		outcome <- q.Tenant(t.Context(), uid, func(sc *queue.Scope) error {
			close(checked) // the edge has obtained the pre-rollback epoch
			<-resume
			_, _, err := s.AdmitUpload(t.Context(), sc.Admitting(), in.Key.UploadID(), []session.Chunk{in},
				session.UploadDetails{Files: 1, Lane: "fresh", EngineEpoch: 1})
			return err
		})
	}()
	<-checked
	drained, err := s.SealEpoch(t.Context(), uid, 1)
	close(resume)
	if err != nil || !drained {
		t.Fatalf("seal: drained=%v err=%v", drained, err)
	}
	if err := <-outcome; !errors.Is(err, queue.ErrState) {
		t.Fatalf("late append was not fenced: %v", err)
	}
	if err := q.Tenant(t.Context(), uid, func(sc *queue.Scope) error {
		_, _, err := s.AdmitUpload(t.Context(), sc.Admitting(), in.Key.UploadID(), []session.Chunk{in},
			session.UploadDetails{Files: 1, Lane: "fresh", EngineEpoch: 3})
		return err
	}); err != nil {
		t.Fatalf("next epoch refused: %v", err)
	}
}

func TestSealBetweenExternalPartsNeverCommitsPartialCustody(t *testing.T) {
	for _, full := range []bool{true, false} {
		name := "seal_between_parts"
		if full {
			name = "committed_manifest_survives_seal"
		}
		t.Run(name, func(t *testing.T) {
			s, q := testStore(t)
			const uid = "external-owner"
			key := session.Key(uid, 100, sha256.Sum256([]byte("one")))
			other := session.Key(uid, 101, sha256.Sum256([]byte("two")))
			content := session.Key(uid, 123, sha256.Sum256([]byte("original")))
			details := session.UploadDetails{Files: 1, Lane: "fresh", EngineEpoch: 3, ContentID: string(content),
				Keys: []session.IdempotencyKey{key, other}}
			first := session.Chunk{UID: uid, Key: key, CaptureStart: 100, CaptureEnd: 101, State: session.Silent}
			second := session.Chunk{UID: uid, Key: other, CaptureStart: 101, CaptureEnd: 102, State: session.Silent}
			appendParts := func(epoch int64, chunks ...session.Chunk) (int, error) {
				var count int
				input := details
				input.EngineEpoch = epoch
				err := q.Tenant(t.Context(), uid, func(sc *queue.Scope) error {
					rows, _, err := s.AdmitUpload(t.Context(), sc.Admitting(), key.UploadID(), chunks, input)
					count = len(rows)
					return err
				})
				return count, err
			}
			if count, err := appendParts(3, first); count != 0 || err != nil {
				t.Fatalf("partial acquired custody: count=%d err=%v", count, err)
			}
			if full {
				if count, err := appendParts(3, second); count != 2 || err != nil {
					t.Fatalf("full manifest failed: count=%d err=%v", count, err)
				}
			}
			if drained, err := s.SealEpoch(t.Context(), uid, 3); err != nil || !drained {
				t.Fatalf("drained=%t err=%v", drained, err)
			}
			receipts, err := s.SealedReceipts(t.Context(), uid, 3, "")
			if err != nil {
				t.Fatal(err)
			}
			if full {
				if len(receipts) != 1 || receipts[0].Handle != key.UploadID() || receipts[0].Cancelled {
					t.Fatalf("receipt lost: %+v", receipts)
				}
				return
			}
			if len(receipts) != 0 {
				t.Fatalf("partial manifest gained a receipt: %+v", receipts)
			}
			if _, err := appendParts(3, second); !errors.Is(err, queue.ErrState) {
				t.Fatalf("late part was not rejected: %v", err)
			}
			if count, err := appendParts(5, first, second); count != 2 || err != nil {
				t.Fatalf("retry with fresh custody failed: count=%d err=%v", count, err)
			}
		})
	}
}

// SCA-9064: an admission that cannot commit by its proof's deadline writes
// nothing and leaves no downstream work, even when the request is already inside.
func TestAdmissionStalledPastItsDeadlineCommitsNothing(t *testing.T) {
	s, q := testStore(t)
	const uid = "late-owner"
	in := session.Chunk{UID: uid, Key: session.Key(uid, 100, sha256.Sum256([]byte("clip"))),
		CaptureStart: 100, CaptureEnd: 101, State: session.Pending, Route: session.GPU,
		Object: session.ObjectRef{URI: "gs://test/a", Generation: 1764313201234567}}
	admit := func(deadline time.Time) error {
		return q.Tenant(t.Context(), uid, func(sc *queue.Scope) error {
			_, _, err := s.AdmitUpload(t.Context(), sc.Admitting(), in.Key.UploadID(), []session.Chunk{in},
				session.UploadDetails{Files: 1, Lane: "fresh", EngineEpoch: 1, AcceptBy: deadline})
			return err
		})
	}
	rows := func() (chunks, sessions, jobs int) {
		t.Helper()
		if err := s.pool.QueryRow(t.Context(), `SELECT
			(SELECT count(*) FROM session_chunks WHERE uid=$1),
			(SELECT count(*) FROM sessions WHERE uid=$1),
			(SELECT count(*) FROM queue_jobs)`, uid).Scan(&chunks, &sessions, &jobs); err != nil {
			t.Fatal(err)
		}
		return chunks, sessions, jobs
	}
	_, _, jobsBefore := rows()
	// The stall is injected inside the admission's transaction: another transaction
	// holds session_chunks until the admission's deadline has passed.
	blocker, err := s.pool.Begin(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if _, err := blocker.Exec(t.Context(), "LOCK TABLE session_chunks IN EXCLUSIVE MODE"); err != nil {
		t.Fatal(err)
	}
	outcome := make(chan error, 1)
	go func() { outcome <- admit(time.Now().Add(300 * time.Millisecond)) }()
	time.Sleep(600 * time.Millisecond)
	if err := blocker.Rollback(t.Context()); err != nil {
		t.Fatal(err)
	}
	if err := <-outcome; !errors.Is(err, session.ErrExpired) {
		t.Fatalf("late admission = %v, want ErrExpired", err)
	}
	if chunks, sessions, jobs := rows(); chunks != 0 || sessions != 0 || jobs != jobsBefore {
		t.Fatalf("a refused admission persisted %d chunks, %d sessions, %d new jobs", chunks, sessions, jobs-jobsBefore)
	}
	// The same admission inside its deadline commits.
	if err := admit(time.Now().Add(time.Minute)); err != nil {
		t.Fatalf("admission inside its deadline = %v", err)
	}
	if chunks, sessions, _ := rows(); chunks != 1 || sessions != 1 {
		t.Fatalf("admitted rows = %d chunks, %d sessions", chunks, sessions)
	}
}

func TestPostFenceStallHoldsOnlyAnAdmissionThatPassedTheFence(t *testing.T) {
	s, q := testStore(t)
	const stall = 400 * time.Millisecond
	s.AfterFence = func(_ context.Context, _ string) { time.Sleep(stall) }
	const uid = "stalled-owner"
	chunk := func(n int64) session.Chunk {
		return session.Chunk{UID: uid, Key: session.Key(uid, float64(100+n), sha256.Sum256([]byte{byte(n)})),
			CaptureStart: float64(100 + n), CaptureEnd: float64(101 + n), State: session.Pending, Route: session.GPU,
			Object: session.ObjectRef{URI: "gs://test/a", Generation: 1764313201234567}}
	}
	admit := func(c session.Chunk, deadline time.Time) (time.Duration, error) {
		start := time.Now()
		err := q.Tenant(t.Context(), uid, func(sc *queue.Scope) error {
			_, _, err := s.AdmitUpload(t.Context(), sc.Admitting(), c.Key.UploadID(), []session.Chunk{c},
				session.UploadDetails{Files: 1, Lane: "fresh", EngineEpoch: 1, AcceptBy: deadline})
			return err
		})
		return time.Since(start), err
	}
	committed := func() (n int) {
		t.Helper()
		if err := s.pool.QueryRow(t.Context(), "SELECT count(*) FROM session_chunks WHERE uid=$1", uid).Scan(&n); err != nil {
			t.Fatal(err)
		}
		return n
	}
	// Past the fence 200 ms before its deadline, then stalled: with a live context the
	// store commits after the deadline (a process that stalls without its context).
	deadline := time.Now().Add(200 * time.Millisecond)
	type result struct {
		took time.Duration
		err  error
	}
	done := make(chan result, 1)
	go func() { took, err := admit(chunk(1), deadline); done <- result{took, err} }()
	time.Sleep(250 * time.Millisecond)
	if n := committed(); n != 0 {
		t.Fatalf("an admission stalled before COMMIT is already visible (%d rows)", n)
	}
	r := <-done
	if r.err != nil || r.took < stall || !time.Now().After(deadline) {
		t.Fatalf("stalled admission = %v after %v, want a commit after the deadline", r.err, r.took)
	}
	if n := committed(); n != 1 {
		t.Fatalf("committed rows = %d, want 1", n)
	}
	// Refused at the fence: no stall, nothing written.
	if took, err := admit(chunk(2), time.Now().Add(-time.Second)); !errors.Is(err, session.ErrExpired) || took >= stall {
		t.Fatalf("refused admission = %v after %v, want ErrExpired with no stall", err, took)
	}
	// No acceptance deadline, no fence: no stall.
	if took, err := admit(chunk(3), time.Time{}); err != nil || took >= stall {
		t.Fatalf("admission without a deadline = %v after %v, want no stall", err, took)
	}
	// The HTTP path bounds the admission context by the proof's expiry, and workerd's
	// hook returns when it ends: a stall that outlives the proof rolls back.
	s.AfterFence = func(ctx context.Context, _ string) {
		select {
		case <-time.After(stall):
		case <-ctx.Done():
		}
	}
	ctx, cancel := context.WithTimeout(t.Context(), 100*time.Millisecond)
	defer cancel()
	c := chunk(4)
	err := q.Tenant(ctx, uid, func(sc *queue.Scope) error {
		_, _, err := s.AdmitUpload(ctx, sc.Admitting(), c.Key.UploadID(), []session.Chunk{c},
			session.UploadDetails{Files: 1, Lane: "fresh", EngineEpoch: 1, AcceptBy: time.Now().Add(time.Second)})
		return err
	})
	if err == nil {
		t.Fatal("an admission whose context ended during the stall committed")
	}
	if n := committed(); n != 2 {
		t.Fatalf("committed rows = %d, want 2 (the canceled admission rolled back)", n)
	}
}

func TestCaptureGapBinding(t *testing.T) {
	s, q := testStore(t)
	ctx := t.Context()
	const (
		trusted = `{"source":"omi","client_device_id":"one","is_locked":false}`
		guessed = `{"source":"omi","client_device_id":"one","untrusted_capture":true,"recovery_id":"file-a"}`
		legacy  = `{"source":"omi","client_device_id":"one","untrusted_capture":true}`
	)
	admit := func(t *testing.T, at float64, meta string) string {
		t.Helper()
		uid := t.Name()
		var row session.Chunk
		err := q.Tenant(ctx, uid, func(sc *queue.Scope) error {
			var err error
			row, _, err = s.Admit(ctx, sc.Admitting(), session.Chunk{
				UID: uid, Key: session.Key(uid, at, sha256.Sum256([]byte("clip"))),
				CaptureStart: at, CaptureEnd: at + 1, State: session.Pending, Route: session.GPU,
				Object: session.ObjectRef{URI: "gs://test/a", Generation: 1}, Metadata: []byte(meta),
			})
			return err
		})
		if err != nil {
			t.Fatal(err)
		}
		return row.SessionID
	}
	for _, tc := range []struct {
		name, first, second string
		join                bool
	}{
		{"device", trusted, `{"source":"omi","client_device_id":"two"}`, false},
		{"source", trusted, `{"source":"phone","client_device_id":"one"}`, false},
		{"lock", trusted, `{"source":"omi","client_device_id":"one","is_locked":true}`, false},
		{"guessed after trusted", trusted, guessed, false},
		{"trusted after guessed", guessed, trusted, false},
		{"different files", guessed, `{"source":"omi","client_device_id":"one","untrusted_capture":true,"recovery_id":"file-b"}`, false},
		{"same file", guessed, guessed, true},
		{"legacy guesses", legacy, legacy, false},
		{"legacy then recovered", legacy, guessed, false},
		{"trusted open session", trusted, trusted, true},
		{"named", `{"conversation_id":"target"}`, `{"conversation_id":"target","client_device_id":"two"}`, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			first := admit(t, 100, tc.first)
			second := admit(t, 101, tc.second)
			if joined := first == second; joined != tc.join {
				t.Errorf("joined = %t, want %t", joined, tc.join)
			}
			if admit(t, 100, tc.first) != first {
				t.Error("retry changed the original session")
			}
		})
	}
	t.Run("nearest compatible", func(t *testing.T) {
		first := admit(t, 100, trusted)
		admit(t, 215, guessed)
		if admit(t, 221, trusted) != first {
			t.Fatal("closer incompatible session masked the 120-second boundary")
		}
	})
	t.Run("mixed legacy session", func(t *testing.T) {
		first := admit(t, 100, trusted)
		admit(t, 101, trusted)
		if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET metadata=$2 WHERE uid=$1 AND capture_start_s=101`, t.Name(), guessed); err != nil {
			t.Fatal(err)
		}
		if admit(t, 102, trusted) == first || admit(t, 101, guessed) != first || admit(t, 100, trusted) != first {
			t.Fatal("admission extended or split an existing mixed recording")
		}
	})
}

type captureWriter struct {
	initialized, flushed session.Metadata
}

func (w *captureWriter) Initialize(_ context.Context, _ queue.Admitting, row session.Session) (session.Conversation, error) {
	w.initialized = row.Metadata
	return session.Conversation{ID: row.ID}, nil
}

func (w *captureWriter) Flush(_ context.Context, _ queue.Admitting, row session.Session, _ []session.Chunk) error {
	w.flushed = row.Metadata
	return nil
}

func TestEstimatedCaptureKeepsBindingAndReachesPublication(t *testing.T) {
	s, q := testStore(t)
	const uid = "estimated"
	ctx := t.Context()
	var writer captureWriter
	err := q.Tenant(ctx, uid, func(sc *queue.Scope) error {
		a := sc.Admitting()
		admit := func(at float64, metadata string) session.Chunk {
			c, _, err := s.Admit(ctx, a, session.Chunk{
				UID: uid, Key: session.Key(uid, at, sha256.Sum256([]byte("clip"))),
				CaptureStart: at, CaptureEnd: at + 1, State: session.Pending, Route: session.GPU,
				Object: session.ObjectRef{URI: "gs://test/a", Generation: 1}, Metadata: []byte(metadata),
			})
			if err != nil {
				t.Fatal(err)
			}
			return c
		}
		first := admit(100, `{"source":"omi","estimated_capture":false}`)
		const estimated = `{"source":"omi","estimated_capture":true}`
		if admit(101, estimated).SessionID != first.SessionID || admit(100, estimated).SessionID != first.SessionID {
			t.Fatal("estimate or retry changed session")
		}
		if err := s.Publish(ctx, a, first.SessionID, time.Now(), &writer); err != nil {
			return err
		}
		if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET state='complete',result='{"words":[]}'::jsonb WHERE uid=$1`, uid); err != nil {
			return err
		}
		if _, err := s.pool.Exec(ctx, `UPDATE sessions SET revision=1,dirty_since=now()-interval '1 hour',last_result_at=now()-interval '1 hour' WHERE uid=$1`, uid); err != nil {
			return err
		}
		return s.Publish(ctx, a, first.SessionID, time.Now(), &writer)
	})
	if err != nil {
		t.Fatal(err)
	}
	for _, meta := range []session.Metadata{writer.initialized, writer.flushed} {
		if !meta.EstimatedCapture || meta.UntrustedCapture || meta.RecoveryID != "" {
			t.Fatal("estimate did not survive publication independently of recovery")
		}
	}
}
