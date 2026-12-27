package sessionstore

import (
	"context"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestReopeningTwoSessionsLocksBothBeforeRefunding(t *testing.T) {
	withLockBench(t, func(b lockBench) {
		b.SecondTranscriber = true
		ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
		defer cancel()
		if err := b.uploadUnder(ctx, session.ExternalUpload, session.AllowanceClaim{Seconds: 1000, Period: claimMonth}, 100, 50000, 50002); err != nil {
			t.Fatal(err)
		}
		// The second session has both an expired chunk and a completed one.
		// The first refund also corrects the completed chunk in this month.
		x := b.chunk(50002).Key
		var sid string
		if err := b.pool.QueryRow(ctx, "SELECT session_id FROM session_chunks WHERE chunk_key=$1", x).Scan(&sid); err != nil {
			t.Fatal(err)
		}
		if _, err := b.pool.Exec(ctx, "UPDATE session_chunks SET state='failed',allowance_deadline=now(),settled_at=now() WHERE chunk_key<>$1", x); err != nil {
			t.Fatal(err)
		}
		if _, err := b.pool.Exec(ctx, "UPDATE session_chunks SET state='complete',settled_at=now(),result='{}',result_revision=1,speech_seconds=0.5 WHERE chunk_key=$1", x); err != nil {
			t.Fatal(err)
		}
		var sessions int
		if err := b.pool.QueryRow(ctx, "SELECT count(DISTINCT session_id) FROM session_chunks").Scan(&sessions); err != nil || sessions != 2 {
			t.Fatal(sessions, err)
		}
		up := make(chan error, 1)
		pub := pg.InTx(ctx, b.pool, func(tx pgx.Tx) error {
			if err := pg.LockSessions(ctx, tx, "owner", []string{sid}); err != nil {
				return err
			}
			go func() {
				up <- b.uploadUnder(ctx, session.ExternalUpload, session.AllowanceClaim{Seconds: 1000, Period: claimMonth}, 100, 50000)
			}()
			b.waiting(ctx, 1)
			return lockChunks(ctx, tx, "owner", []session.IdempotencyKey{x}) // closeSession and SettleAudio do this
		})
		if pub != nil {
			t.Fatal(pub)
		}
		if u := <-up; u != nil {
			t.Fatal(u)
		}
	})
}

// The first vendor was already sent the audio. Losing the last lease before the
// second grant lets the phone replace the copy, but cannot buy a third send.
func TestReuploadKeepsTheVendorResendLimit(t *testing.T) {
	withLockBench(t, func(b lockBench) {
		b.SecondTranscriber = true
		ctx := t.Context()
		if err := b.upload(ctx, session.ExternalUpload, 100); err != nil {
			t.Fatal(err)
		}
		if _, err := b.pool.Exec(ctx, `UPDATE session_chunks SET state='reserved',route='soniox',attempts=3,
 lease_until=now()-interval '1 second',authorized_at=NULL,
 metadata=COALESCE(metadata,'{}'::jsonb)||'{"vendor_resend":"unresolved"}'::jsonb`); err != nil {
			t.Fatal(err)
		}
		if held, err := b.Claim(ctx, session.Soniox, 1, 7200, time.Minute); err != nil || len(held) != 0 {
			t.Fatal(held, err)
		}
		if err := b.upload(ctx, session.ExternalUpload, 100, 102); err != nil {
			t.Fatal(err)
		}
		var state, reason, route string
		var canSendAgain bool
		if err := b.pool.QueryRow(ctx, `SELECT state,route,COALESCE(metadata->>'vendor_resend',''),`+mayResend+`
 FROM session_chunks c WHERE capture_start_s=100`).Scan(&state, &route, &reason, &canSendAgain); err != nil {
			t.Fatal(err)
		}
		if state != "pending" || route != "soniox" || reason != "unresolved" || canSendAgain {
			t.Fatalf("state=%s route=%s resend=%q canSendAgain=%t", state, route, reason, canSendAgain)
		}
	})
}

func TestReopenBeforeBindingSuccessor(t *testing.T) {
	withLockBench(t, func(b lockBench) {
		b.SecondTranscriber = true
		ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
		defer cancel()
		if err := b.upload(ctx, session.ExternalUpload, 100, 101); err != nil {
			t.Fatal(err)
		}
		if _, err := b.pool.Exec(ctx, "UPDATE session_chunks SET state='failed',allowance_deadline=now(),settled_at=now() WHERE capture_start_s=100"); err != nil {
			t.Fatal(err)
		}
		first := session.Session{UID: "owner", ID: b.chunk(100).Key.SessionID()}
		if err := pg.InTx(ctx, b.pool, func(tx pgx.Tx) error {
			return closeSession(ctx, tx, first, session.ClosedError{Keys: []session.IdempotencyKey{b.chunk(101).Key}})
		}); err != nil {
			t.Fatal(err)
		}
		up := make(chan error, 1)
		pub := pg.InTx(ctx, b.pool, func(tx pgx.Tx) error {
			if err := pg.LockSessions(ctx, tx, first.UID, []string{first.ID}); err != nil {
				return err
			}
			go func() { up <- b.upload(ctx, session.ExternalUpload, 100, 102) }()
			b.waiting(ctx, 1)
			_, err := successor(ctx, tx, first)
			return err
		})
		if pub != nil {
			t.Fatal(pub)
		}
		if err := <-up; err != nil {
			t.Fatal(err)
		}
		var sid string
		if err := b.pool.QueryRow(ctx, "SELECT session_id FROM session_chunks WHERE capture_start_s=102").Scan(&sid); err != nil || sid != session.SuccessorID(first.ID) {
			t.Fatalf("fresh chunk joined %q: %v", sid, err)
		}
	})
}

func TestReopeningEmptySessionKeepsAdjacentSpeech(t *testing.T) {
	for _, order := range [][]float64{{100, 102}, {102, 100}} {
		withLockBench(t, func(b lockBench) {
			b.SecondTranscriber = true
			ctx := t.Context()
			if err := b.upload(ctx, session.ExternalUpload, 100); err != nil {
				t.Fatal(err)
			}
			if _, err := b.pool.Exec(ctx, "UPDATE session_chunks SET state='failed',allowance_deadline=now(),settled_at=now(); UPDATE sessions SET empty_at=now()"); err != nil {
				t.Fatal(err)
			}
			if err := b.upload(ctx, session.ExternalUpload, order...); err != nil {
				t.Fatal(err)
			}
			var n int
			if err := b.pool.QueryRow(ctx, "SELECT count(*) FROM session_chunks WHERE state='pending' AND session_id=$1", b.chunk(100).Key.SessionID()).Scan(&n); err != nil || n != 2 {
				t.Fatalf("order %v: %d chunks in original session: %v", order, n, err)
			}
		})
	}
}

func TestReuploadCannotForgetPaidJob(t *testing.T) {
	for _, meta := range []string{`{"vendor_job":"job"}`, `{"vendor_job":"job","vendor_resend":"unresolved"}`} {
		withLockBench(t, func(b lockBench) {
			b.SecondTranscriber = true
			ctx := t.Context()
			if err := b.upload(ctx, session.ExternalUpload, 100); err != nil {
				t.Fatal(err)
			}
			if _, err := b.pool.Exec(ctx, `UPDATE session_chunks SET state='reserved',route='soniox',attempts=3,
 lease_until=now()-interval '1 second',authorized_at=NULL,metadata=$1::jsonb`, meta); err != nil {
				t.Fatal(err)
			}
			if held, err := b.Claim(ctx, session.Soniox, 1, 7200, time.Minute); err != nil || len(held) != 0 {
				t.Fatal(held, err)
			}
			if err := b.upload(ctx, session.ExternalUpload, 100, 102); err != nil {
				t.Fatal(err)
			}
			var kept bool
			if err := b.pool.QueryRow(ctx, `SELECT state='failed' AND allowance_deadline IS NULL AND attempts=3 AND metadata->>'vendor_job'='job'
 FROM session_chunks WHERE capture_start_s=100`).Scan(&kept); err != nil || !kept {
				t.Fatalf("lost paid job %s: %v", meta, err)
			}
		})
	}
}

func TestIneligibleRepeatLeavesEmptySessionAlone(t *testing.T) {
	withLockBench(t, func(b lockBench) {
		b.SecondTranscriber = true
		ctx := t.Context()
		if err := b.upload(ctx, session.ExternalUpload, 100); err != nil {
			t.Fatal(err)
		}
		if _, err := b.pool.Exec(ctx, `UPDATE session_chunks SET state='failed',allowance_deadline=now(),settled_at=now(),staging_purge_at=now();
 UPDATE sessions SET empty_at=now()`); err != nil {
			t.Fatal(err)
		}
		if err := b.upload(ctx, session.ExternalUpload, 100, 102); err != nil {
			t.Fatal(err)
		}
		var empty bool
		if err := b.pool.QueryRow(ctx, "SELECT empty_at IS NOT NULL FROM sessions WHERE session_id=$1", b.chunk(100).Key.SessionID()).Scan(&empty); err != nil || !empty {
			t.Fatalf("ineligible repeat reopened the empty session: %v", err)
		}
	})
}
