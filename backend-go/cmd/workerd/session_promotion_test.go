package main

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestPromotionPassesUnreadableFinishes(t *testing.T) {
	t.Parallel()
	f := openRecordFixture(t, nil)
	ctx := t.Context()
	if _, err := f.pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO session_record_retention(uid,conversation_id,blocked)
		SELECT 'owner',i::text,false FROM generate_series(1,2) i;
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed,last_chunk_at,
			kind,target_conversation_id,finish)
		SELECT 'owner',i::text,i::text,1,2,1,1,now()+i*interval '1 second','native_record',i::text,
			CASE WHEN i=1 THEN '{"revision":"bad"}'::jsonb
			ELSE '{"job_id":"job","revision":1,"upload_revision":1,"sealed_at":2}'::jsonb END
		FROM generate_series(1,2) i`); err != nil {
		t.Fatal(err)
	}
	if err := f.runtime.promote(ctx); !errors.Is(err, session.ErrInvalid) {
		t.Fatalf("expected unreadable Finish to be reported, got %v", err)
	}
	if f.count("SELECT count(*) FROM sessions WHERE finished_at IS NOT NULL AND session_id='2'") != 1 ||
		f.count("SELECT count(*) FROM sessions WHERE finished_at IS NOT NULL") != 1 {
		t.Fatal("only the healthy recording on the page should be promoted")
	}
	if _, err := f.pool.Exec(ctx, `UPDATE sessions SET finish='{"job_id":"fixed","revision":1,"upload_revision":1,"sealed_at":2}'
		WHERE session_id='1'`); err != nil {
		t.Fatal(err)
	}
	if err := f.runtime.promote(ctx); err != nil ||
		f.count("SELECT count(*) FROM sessions WHERE finished_at IS NOT NULL AND session_id='1'") != 1 {
		t.Fatalf("did not revisit the repaired recording: %v", err)
	}
}
