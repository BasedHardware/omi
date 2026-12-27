package main

import (
	"context"
	"errors"
	"testing"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

func TestConfirmedDeletionWhileOwnerBusyInvalidatesReturn(t *testing.T) {
	f, _ := lateRecording(t)
	if err := f.publishExternal(missingCard{f.runtime.writer}); err != nil {
		t.Fatal(err)
	}
	f.passes(1)
	if f.count("SELECT count(*) FROM session_privacy_purges WHERE wait_reason='restore'") != 1 {
		t.Fatal("cleanup did not see a live card")
	}

	f.writeTombstone(f.sid)
	f.removeConversation(f.sid)
	ctx := t.Context()
	tx, err := f.pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if rollbackErr := tx.Rollback(context.Background()); rollbackErr != nil && !errors.Is(rollbackErr, pgx.ErrTxClosed) {
			t.Error(rollbackErr)
		}
	})
	if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock_shared("+pg.SessionPrivacyLockKey+")", f.uid); err != nil {
		t.Fatal(err)
	}
	f.passes(1)
	if err := tx.Rollback(ctx); err != nil {
		t.Fatal(err)
	}

	if f.count("SELECT count(*) FROM session_privacy_purges WHERE retry_at>now() AND fenced_at IS NULL") != 1 {
		t.Fatal("expected a busy owner to delay the purge")
	}
	before := everything(t, f.pool)
	if err := giveBack(ctx, f.pool, f.uid, f.sid); err == nil || everything(t, f.pool) != before {
		t.Fatal("an earlier live check let the operator return a deleted recording")
	}
	f.passes(4)
	f.checkErased(f.sid)
}
