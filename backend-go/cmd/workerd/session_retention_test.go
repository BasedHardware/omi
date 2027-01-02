package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgconn"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchfollow"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func (f *recordFixture) setRetention(present bool, marker any) {
	f.t.Helper()
	ctx := f.t.Context()
	ref := f.db.Raw.Doc("users/" + f.uid + "/conversations/recording")
	snap, err := ref.Get(ctx)
	if err != nil {
		f.t.Fatal(err)
	}
	row := snap.Data()
	const field = "retained_without_transcription_at"
	if present {
		f.operation = time.Now().UTC().Truncate(time.Microsecond)
		if err = f.store.RecordRetention(ctx, f.uid, "recording", f.operation, snap.UpdateTime, false); err != nil {
			f.t.Fatal(err)
		}
		row[field] = marker
	} else {
		delete(row, field)
	}
	result, err := ref.Set(ctx, row)
	if err == nil && !present {
		err = f.store.RecordRetention(ctx, f.uid, "recording", f.operation, result.UpdateTime, true)
	}
	if err != nil {
		f.t.Fatal(err)
	}
}

func TestRetentionFencesNativeFlush(t *testing.T) {
	t.Parallel()
	p := newRetentionProbe(t)
	ctx := t.Context()
	p.settle()
	if err := p.publish(); err != nil { // Bind without flushing.
		t.Fatal(err)
	}
	ref := p.db.Raw.Doc("users/" + p.uid + "/conversations/recording")
	snap, err := ref.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	p.operation = time.Now().UTC().Truncate(time.Microsecond)
	if err = p.store.RecordRetention(ctx, p.uid, "recording", p.operation, snap.UpdateTime, false); err != nil {
		t.Fatal(err)
	}
	// The SQL block has returned, but the marker is not yet in Firestore.
	if err = p.publish(); !errors.Is(err, session.ErrRetained) || p.ops["record/write"] != 0 || p.state().flushed != 0 {
		t.Fatalf("flush crossed the block: %v", err)
	}
	row := snap.Data()
	row["retained_without_transcription_at"] = p.operation
	if _, err = ref.Set(ctx, row); err != nil {
		t.Fatal(err)
	}
	p.setRetention(false, nil)

	// In the opposite order the operator must wait through the Firestore write.
	checked := false
	p.runtime.records.writer.StoredBytes = func(string, rules.AssignmentRow, rules.AssignmentWrite) int {
		_, lockErr := p.pool.Exec(ctx, `SELECT FROM session_record_retention
			WHERE uid=$1 AND conversation_id='recording' FOR UPDATE NOWAIT`, p.uid)
		var pgErr *pgconn.PgError
		if !errors.As(lockErr, &pgErr) || pgErr.Code != "55P03" {
			t.Errorf("operator could acquire the publication lock: %v", lockErr)
		}
		checked = true
		return 1
	}
	if err = p.publish(); err != nil || !checked || p.ops["record/write"] != 1 || p.state().flushed == 0 {
		t.Fatalf("retry after undo: checked=%v err=%v", checked, err)
	}
}

func TestRetainedNativePublicationAndPromotion(t *testing.T) {
	t.Parallel()
	f := openRecordFixture(t, nil)
	ctx := t.Context()
	if f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}) != http.StatusOK {
		t.Fatal("admit")
	}
	f.settle()
	publish := func(want error) {
		t.Helper()
		f.scope(func(a queue.Admitting) error {
			err := f.store.Publish(ctx, a, f.sid, time.Now(), f.runtime.records.writer)
			if !errors.Is(err, want) {
				t.Fatalf("publish %v, want %v", err, want)
			}
			return nil
		})
	}
	for range 2 {
		f.setRetention(true, nil)
		publish(session.ErrRetained)
		if f.ops["record/write"] != 0 || f.state().flushed != 0 {
			t.Fatal("published retained recording")
		}
		f.setRetention(false, nil)
		publish(nil)
	}
	f.setRetention(true, "bad")
	if err := f.runtime.promote(ctx); err != nil || f.state().finished {
		t.Fatalf("promoted after marker: %v", err)
	}
	f.scope(func(a queue.Admitting) error {
		outbox := batchfollow.SessionOutbox{Docs: f.db.Store}
		got, err := outbox.EnqueueSession(ctx, a, session.Session{Kind: session.NativeRecord, UID: f.uid, ID: f.sid, ConversationID: "recording"}, time.Now())
		if got != session.SummaryDeferred {
			t.Fatalf("summary: %v", got)
		}
		return err
	})
	f.setRetention(false, nil)

	if err := f.runtime.promote(ctx); err != nil {
		t.Fatal(err)
	}
	if err := f.runtime.promote(ctx); err != nil || !f.state().finished || f.ops["record/write"] != 1 {
		t.Fatalf("rollback: %v", err)
	}
}

func TestFinishPromotionSkipsRetainedPageAndRetries(t *testing.T) {
	t.Parallel()
	f := openRecordFixture(t, nil)
	ctx := t.Context()
	if _, err := f.pool.Exec(ctx, "INSERT INTO queue_tenants(uid) VALUES ($1) ON CONFLICT DO NOTHING", f.uid); err != nil {
		t.Fatal(err)
	}
	raw, err := json.Marshal(f.finish)
	if err != nil {
		t.Fatal(err)
	}
	for i := range 33 {
		id := fmt.Sprintf("r%02d", i)
		fields := map[string]any{"record_lane_owner": "batch_live_v1"}
		if i < 32 {
			fields["retained_without_transcription_at"] = nil
		}
		if _, err := f.db.Raw.Doc("users/"+f.uid+"/conversations/"+id).Set(ctx, fields); err != nil {
			t.Fatal(err)
		}
		_, err := f.pool.Exec(ctx, `INSERT INTO sessions
            (uid,session_id,conversation_id,target_conversation_id,kind,finish,revision,flushed,
             capture_start_s,capture_end_s,last_chunk_at)
            VALUES ($1,$2,$2,$2,'native_record',$3,1,1,1,2,to_timestamp($4))`, f.uid, id, raw, float64(100+i))
		if err != nil {
			t.Fatal(err)
		}
	}
	if _, err := f.pool.Exec(ctx, `INSERT INTO session_record_retention(uid,conversation_id,blocked)
 SELECT uid,session_id,session_id<>'r32' FROM sessions`); err != nil {
		t.Fatal(err)
	}
	for i := 1; i <= 5; i++ {
		err := f.runtime.promote(ctx)
		if err != nil {
			t.Fatal(err)
		}
		if i >= 2 && f.count("SELECT count(*) FROM sessions WHERE finished_at IS NOT NULL AND session_id='r32'") != 1 {
			t.Fatal("eligible row starved")
		}
		if f.count("SELECT count(*) FROM sessions WHERE finished_at IS NOT NULL AND session_id!='r32'") != 0 {
			t.Fatal("promoted a marked row")
		}
	}
	for _, id := range []string{"r00", "r01"} {
		if _, err := f.db.Raw.Doc("users/"+f.uid+"/conversations/"+id).Set(ctx, map[string]any{"record_lane_owner": "batch_live_v1"}); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := f.pool.Exec(ctx, "UPDATE session_record_retention SET blocked=false WHERE conversation_id IN ('r00','r01'); UPDATE sessions SET deleted_at=clock_timestamp() WHERE session_id='r01'"); err != nil {
		t.Fatal(err)
	}

	for range 2 {
		if err := f.runtime.promote(ctx); err != nil {
			t.Fatal(err)
		}
	}
	if f.count("SELECT count(*) FROM sessions WHERE finished_at IS NOT NULL AND session_id IN ('r00','r32')") != 2 ||
		f.count("SELECT count(*) FROM sessions WHERE finished_at IS NOT NULL") != 2 {
		t.Fatal("incorrect rollback or deletion")
	}
}
