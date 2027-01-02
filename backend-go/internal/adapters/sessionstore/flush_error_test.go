package sessionstore

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

var errRefusedWrite = errors.New("document write refused")

type refusingWriter struct{}

func (refusingWriter) Initialize(context.Context, queue.Admitting, session.Session) (session.Conversation, error) {
	return session.Conversation{}, errRefusedWrite
}

func (refusingWriter) Flush(context.Context, queue.Admitting, session.Session, []session.Chunk) error {
	return errRefusedWrite
}

// A failed flush reports what it tried to publish, so a stuck session can be sized without its identity.
func TestFailedFlushReportsItsSize(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	const uid = "flush-size"
	var sid string
	err := q.Tenant(ctx, uid, func(sc *queue.Scope) error {
		sid = addComputeChunk(t, s, sc.Admitting(), 100, session.GPU).SessionID
		addComputeChunk(t, s, sc.Admitting(), 110, session.GPU)
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if _, err = s.pool.Exec(ctx, `UPDATE session_chunks SET state='complete',result='{"words":[]}'::jsonb WHERE uid=$1`, uid); err != nil {
		t.Fatal(err)
	}
	if _, err = s.pool.Exec(ctx, `UPDATE sessions SET conversation_id='target',revision=7,flushed=4,first_flush_started_at=now(),
		dirty_since=now()-interval '1 hour',last_result_at=now()-interval '1 hour' WHERE uid=$1`, uid); err != nil {
		t.Fatal(err)
	}
	var stored int
	if err = s.pool.QueryRow(ctx, `SELECT sum(length(result::text)) FROM session_chunks WHERE uid=$1`, uid).Scan(&stored); err != nil {
		t.Fatal(err)
	}
	err = q.Tenant(ctx, uid, func(sc *queue.Scope) error {
		return s.Publish(ctx, sc.Admitting(), sid, time.Now(), refusingWriter{})
	})
	failure, ok := errors.AsType[*FlushError](err)
	if !ok || !errors.Is(err, errRefusedWrite) {
		t.Fatalf("flush error: %v", err)
	}
	if failure.Kind != "external_upload" || failure.NeverFlushed || failure.Chunks != 2 || failure.ResultBytes != stored || failure.Lag != 3 {
		t.Fatalf("flush size: %+v, want 2 chunks, %d result bytes and a lag of 3", *failure, stored)
	}
}

func TestFlushClassification(t *testing.T) {
	for _, tc := range []struct {
		kind                                 session.Kind
		protection, wantKind, wantProtection string
	}{
		{session.NativeRecord, "enhanced", "native_record", "enhanced"},
		{session.WAL, "standard", "wal", "standard"},
		{"", "", "external_upload", "unknown"},
		{"private-owner", "private-text", "unknown", "unknown"},
	} {
		got := flushStats(session.Session{Kind: tc.kind, Protection: tc.protection})
		if got.Kind != tc.wantKind || got.Protection != tc.wantProtection || !got.NeverFlushed {
			t.Fatal("unexpected classification")
		}
	}
}
