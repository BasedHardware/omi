package sessionstore

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A refusal skips the failed chunk a release is reopening, so the two must take turns.
func TestAReleaseWaitsForARefusalInProgress(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	f.expire("owner")
	refusal, err := f.pool.Begin(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if undo := refusal.Rollback(context.Background()); undo != nil && !errors.Is(undo, pgx.ErrTxClosed) {
			t.Error(undo)
		}
	}()
	if _, err = refusal.Exec(t.Context(), "SELECT pg_advisory_xact_lock("+pg.SessionPrivacyLockKey+")", "owner"); err != nil {
		t.Fatal(err)
	}
	if _, err = refusal.Exec(t.Context(), `INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ('owner',now(),0,'',true,false)`); err != nil {
		t.Fatal(err)
	}
	released := make(chan error, 1)
	go func() {
		_, releaseErr := f.ReleasePaid(t.Context(), "owner", "payment", &session.AllowanceClaim{Funded: true}, false)
		released <- releaseErr
	}()
	for waiting := 0.0; waiting == 0; {
		select {
		case early := <-released:
			t.Fatalf("release did not wait for the refusal: %v", early)
		case <-time.After(10 * time.Millisecond):
			waiting = f.one(`SELECT count(*) FROM pg_locks WHERE locktype='advisory' AND NOT granted AND database=(SELECT oid FROM pg_database WHERE datname=current_database())`)
		}
	}
	if err = refusal.Commit(t.Context()); err != nil {
		t.Fatal(err)
	}
	if err = <-released; !errors.Is(err, queue.ErrErased) {
		t.Fatalf("release after the refusal = %v", err)
	}
	if closed := f.one(`SELECT count(*) FROM session_chunks WHERE state='failed'`); closed != 1 {
		t.Fatal("reopened audio of a refused owner")
	}
}

// A deletion found while publishing holds the session and then fails its waiting chunks.
func TestAReleaseAndADeletedSessionTakeTheirLocksInOneOrder(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	admitRecording(t, f.Store, "owner", 1060, 40)
	f.exec(`UPDATE session_chunks SET ready_at='infinity',allowance_deadline=COALESCE(allowance_deadline,statement_timestamp()+interval '1 day')`)
	f.expire("owner")
	var id string
	if err := f.pool.QueryRow(t.Context(), "SELECT session_id FROM sessions").Scan(&id); err != nil {
		t.Fatal(err)
	}
	released := make(chan error, 1)
	err := pg.InTx(t.Context(), f.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(t.Context(), "SELECT FROM sessions FOR NO KEY UPDATE"); err != nil {
			return err
		}
		go func() {
			_, releaseErr := f.ReleasePaid(t.Context(), "owner", "payment", &session.AllowanceClaim{Funded: true}, false)
			released <- releaseErr
		}()
		waitForRowLock(t.Context(), t, f.Store)
		return markSessionDeleted(t.Context(), tx, "owner", id)
	})
	if releaseErr := <-released; err != nil || releaseErr != nil {
		t.Fatalf("deletion: %v; release: %v", err, releaseErr)
	}
	if open := f.one("SELECT count(*) FROM session_chunks WHERE state<>'failed'"); open != 0 {
		t.Fatalf("%v chunks of a deleted session are waiting for work", open)
	}
}
