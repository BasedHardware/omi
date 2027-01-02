package main

import (
	"crypto/sha256"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// The limit is how many pieces are ever sent, so a restart can't add a batch. The audio
// that expires first goes first, and only one replica holds the recovery.
func TestRecoveryLimitSurvivesRestarts(t *testing.T) {
	t.Parallel()
	f := newHandoverFixture(t)
	f.failAsOldWorker(session.Modulate)
	ctx := t.Context()
	f.exec(`INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,object_uri,object_generation,
 metadata,reservation,reserved_at,authorized_at,settled_at)
 SELECT uid,'copy-'||n,session_id,capture_start_s,capture_end_s,state,route,object_uri,(extract(epoch FROM now()-n*interval '1 day')*1000000)::bigint,
 metadata,reservation,reserved_at,authorized_at,settled_at FROM session_chunks CROSS JOIN generate_series(1,6)n`)
	totals := f.rescue(chunkRecovery{count: true})
	wantOutcomes(t, totals, map[string]any{"sendable": 7.0})
	days, ok := totals["copy_expires"].(map[string]any)
	if !ok || len(days) != 7 || totals["people"] != 1.0 || totals["recordings"] != 1.0 || totals["audio_seconds"] == 0.0 {
		t.Fatalf("totals %v", totals)
	}
	sent := func() (keys string) {
		if err := f.pool.QueryRow(ctx, "SELECT COALESCE(string_agg(chunk_key,',' ORDER BY chunk_key),'') FROM session_chunks WHERE state='pending'").Scan(&keys); err != nil {
			t.Fatal(err)
		}
		return keys
	}
	for range 2 {
		f.rescue(chunkRecovery{limit: 2})
		if got := sent(); got != "copy-5,copy-6" {
			t.Fatalf("sent %q", got)
		}
	}
	f.rescue(chunkRecovery{limit: 3})
	if got := sent(); got != "copy-4,copy-5,copy-6" {
		t.Fatalf("sent %q", got)
	}
	dsn := f.pool.Config().ConnString()
	a, b := &leader{dsn: dsn, recovery: true}, &leader{dsn: dsn, recovery: true}
	defer a.Close(ctx)
	defer b.Close(ctx)
	if !a.Acquire(ctx) || b.Acquire(ctx) {
		t.Fatal("expected a single recovery leader")
	}
}

// An owner who left Go and came back sends the same file at a later epoch, whose receipt is new.
func TestExpiredHoldIsSentAgainAtALaterEpoch(t *testing.T) {
	t.Parallel()
	f := newResendFixture(t)
	content := string(session.OriginalKey("content", 1))
	key := session.Key("owner", handoverKeyStart, sha256.Sum256([]byte("clip")))
	at := func(epoch, left int64) session.UploadReceipt {
		t.Helper()
		now := time.Now().UTC()
		receipt, err := session.Intake{Queue: f.gpu.queue, Store: f.gpu.store, Objects: f.objects}.AdmitUpload(t.Context(), "owner",
			[]session.Audio{clipAt(handoverKeyStart)}, session.UploadDetails{Files: 1, Lane: "backfill", ContentID: content, EngineEpoch: epoch,
				Keys: []session.IdempotencyKey{key}, Plan: &session.PlanObservation{Plan: "basic", Now: now},
				Allowance: &session.AllowanceClaim{Seconds: left, Period: now.Format("2006-01")}})
		if err != nil {
			t.Fatal(err)
		}
		return receipt
	}
	at(1, 0)
	f.expireHolds()
	if _, err := f.gpu.store.SealEpoch(t.Context(), "owner", 1); err != nil {
		t.Fatal(err)
	}
	if !at(2, 600).Inserted || f.transcribe() != 1 {
		t.Fatal("not reopened at the later epoch")
	}
}
