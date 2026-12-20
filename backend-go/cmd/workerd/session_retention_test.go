package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchfollow"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func (f *recordFixture) setRetention(present bool, marker any) {
	f.t.Helper()
	row := f.recording()
	const field = "retained_without_transcription_at"
	if present {
		row[field] = marker
	} else {
		delete(row, field)
	}
	if _, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc("recording").Set(f.t.Context(), row); err != nil {
		f.t.Fatal(err)
	}
}

func TestRetainedNativeAdmissionAndGrant(t *testing.T) {
	f := openRecordFixture(t, nil)
	wire := sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}
	for _, value := range []any{nil, false, "bad", time.Unix(9999, 0)} {
		f.setRetention(true, value)
		if code := f.admit(wire); code != http.StatusForbidden || f.count("SELECT count(*) FROM sessions") != 0 {
			t.Fatalf("marked admission %d", code)
		}
	}
	f.setRetention(false, nil)
	if f.admit(wire) != http.StatusOK {
		t.Fatal("unmarked refused")
	}
	f.setRetention(true, false)
	if f.admit(wire) != http.StatusForbidden || f.count("SELECT count(*) FROM session_chunks") != 1 {
		t.Fatal("replay changed custody")
	}
	// Same bytes and capture time, but the retry supplies an unmarked target.
	// The persisted chunk still belongs to the retained recording.
	replay := recordAdmission(f.audio, wire)
	replay.Chunks[0].Meta.ConversationID = "different"
	if got := f.post(f.uid, replay); got != http.StatusForbidden {
		t.Fatalf("canonical replay: %d", got)
	}
	leases, err := f.store.Claim(t.Context(), session.GPU, 1, 400, time.Minute)
	if err != nil || len(leases) != 1 {
		t.Fatalf("claim: %v", err)
	}
	held := leases[0]
	f.scope(func(a queue.Admitting) error {
		granted, err := f.store.Authorize(t.Context(), a, held.Chunk.Key, held.Reservation())
		if granted {
			t.Fatal("authorized retained recording")
		}
		return err
	})
}

func TestRetainedWhileGrantWaitsForChunk(t *testing.T) {
	f := openRecordFixture(t, nil)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	if f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}) != http.StatusOK {
		t.Fatal("admit")
	}
	leases, err := f.store.Claim(ctx, session.GPU, 1, 400, time.Minute)
	if err != nil || len(leases) != 1 {
		t.Fatalf("claim: %v", err)
	}
	h := leases[0]
	tx, err := f.pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	released := false
	defer func() {
		if !released {
			if rollbackErr := tx.Rollback(t.Context()); rollbackErr != nil {
				t.Error(rollbackErr)
			}
		}
	}()
	if _, err = tx.Exec(ctx, "SELECT 1 FROM session_chunks WHERE uid=$1 FOR UPDATE", f.uid); err != nil {
		t.Fatal(err)
	}
	f.scope(func(a queue.Admitting) error {
		result := make(chan error, 1)
		go func() {
			ok, grantErr := f.store.Authorize(ctx, a, h.Chunk.Key, h.Reservation())
			if ok {
				grantErr = errors.New("granted after retention")
			}
			result <- grantErr
		}()
		for {
			var blocked bool
			if err := tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM pg_stat_activity
				WHERE datname=current_database() AND pg_backend_pid()=ANY(pg_blocking_pids(pid)))`).Scan(&blocked); err != nil {
				return err
			}
			if blocked {
				break
			}
			time.Sleep(10 * time.Millisecond)
		}
		f.setRetention(true, nil)
		released = true
		if err := tx.Rollback(ctx); err != nil {
			return err
		}
		return <-result
	})
	if f.count("SELECT count(*) FROM session_chunks WHERE authorized_at IS NOT NULL") != 0 {
		t.Fatal("refused grant left a paid reservation")
	}
	// An unmarked retry can still win exactly once. A later marker vetoes dispatch.
	f.setRetention(false, nil)
	f.scope(func(a queue.Admitting) error {
		for _, want := range []bool{true, false} {
			if ok, err := f.store.Authorize(ctx, a, h.Chunk.Key, h.Reservation()); err != nil || ok != want {
				t.Fatalf("retry: %t %v", ok, err)
			}
		}
		f.setRetention(true, false)
		if ok, err := f.store.RecheckGPU(ctx, a, h.Chunk.Key, h.Reservation(), true); err != nil || ok {
			t.Fatalf("dispatch: %t %v", ok, err)
		}
		return nil
	})
}

func TestRetainedNativePublicationAndPromotion(t *testing.T) {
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
		if got != session.SummaryParked {
			t.Fatalf("summary: %v", got)
		}
		return err
	})
	f.setRetention(false, nil)
	f.runtime.promotionRetry = time.Now().Add(-time.Second)
	if err := f.runtime.promote(ctx); err != nil {
		t.Fatal(err)
	}
	if err := f.runtime.promote(ctx); err != nil || !f.state().finished || f.ops["record/write"] != 1 {
		t.Fatalf("rollback: %v", err)
	}
}

func TestFinishPromotionSkipsRetainedPageAndRetries(t *testing.T) {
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
	if _, err := f.pool.Exec(ctx, "UPDATE sessions SET deleted_at=clock_timestamp() WHERE session_id='r01'"); err != nil {
		t.Fatal(err)
	}
	f.runtime.promotionRetry = time.Now().Add(-time.Second)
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
