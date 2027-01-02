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
	t.Parallel()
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
