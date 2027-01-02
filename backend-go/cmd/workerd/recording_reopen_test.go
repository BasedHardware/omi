package main

import (
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/recordingfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// Python's published words outrank an "open", so late audio must still leave
// workerd a row it can claim and seal.
func TestLateAudioAfterPublishedWordsIsSealedAgain(t *testing.T) {
	ctx, b := t.Context(), docstoretest.Open(t)
	h := queuetest.Open(t, queuetest.Policy())
	pool, err := pgxpool.New(ctx, h.URL)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	sql := sessionstore.New(pool, h.Store)
	if err = sql.Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	if err = sessionprivacy.New(pool).Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	put := func(path string, f map[string]any) {
		t.Helper()
		if _, e := b.Raw.Doc(path).Set(ctx, f); e != nil {
			t.Fatal(e)
		}
	}
	const capture = "users/owner/conversations/capture"
	start := time.Now().Add(-time.Hour).Truncate(time.Second)
	end := start.Add(time.Minute)
	put("users/owner", map[string]any{"private_cloud_sync_enabled": true})
	put(capture, map[string]any{
		"status": "completed", "record_seal_engine": "go", "record_lane_owner": "batch_live_v1", "private_cloud_sync_enabled": true,
		"started_at": start, "finished_at": end,
		"audio_files": []any{map[string]any{"id": "audio", "uid": "owner", "conversation_id": "capture",
			"chunk_spans": []any{map[string]any{"start": start.Unix(), "end": end.Unix()}}}},
	})
	pusher := pushdrecord.Store{Docs: b.Store, Clock: clock.System{}, Producer: pushdrecord.Producer{Pod: "pusher", StartedAt: 1},
		Config: pushdrecord.Config{Stage: "prod", RecordingShadow: true, WorkerSeal: true}}
	drain := recordingfacts.Drain{Clock: clock.System{}, Docs: b.Store, Queue: h.Store, Store: sql}
	state := func(want, engine string) {
		t.Helper()
		if e := drain.Pass(ctx); e != nil {
			t.Fatal(e)
		}
		var got, by string
		if e := pool.QueryRow(ctx, "SELECT state,engine FROM recordings").Scan(&got, &by); e != nil || got != want || by != engine {
			t.Fatalf("state %s by %s, want %s by %s: %v", got, by, want, engine, e)
		}
	}
	record := func(token string) {
		t.Helper()
		if ok, _, e := pusher.Begin(ctx, "owner", "capture", token); e != nil || !ok {
			t.Fatalf("begin %t: %v", ok, e)
		}
		if e := pusher.Clear(ctx, "owner", "capture", token); e != nil {
			t.Fatal(e)
		}
	}
	claim := func() []sessionstore.DueRecording {
		t.Helper()
		if _, e := pool.Exec(ctx, "UPDATE recordings SET deadline_at=now()-interval '1 second' WHERE deadline_at IS NOT NULL"); e != nil {
			t.Fatal(e)
		}
		rows, e := sql.ClaimRecordings(ctx)
		if e != nil {
			t.Fatal(e)
		}
		return rows
	}
	sealed := func() {
		t.Helper()
		rows := claim()
		if len(rows) != 1 {
			t.Fatalf("claimed %d recordings", len(rows))
		}
		r := rows[0]
		proof := pushdrecord.PodProof{At: time.Now(), Present: map[string]bool{"worker": true}}
		outcome, e := pusher.RecoverDue(ctx, r.UID, r.CID, r.Bytes, proof, r.State == "words_saved")
		if e != nil || outcome != "sealed" {
			t.Fatalf("outcome %q: %v", outcome, e)
		}
		if e = h.Store.Tenant(ctx, r.UID, func(sc *queue.Scope) error {
			return sql.FinishRecording(ctx, sc.Admitting(), r, outcome)
		}); e != nil {
			t.Fatal(e)
		}
		snap, e := b.Raw.Doc(capture).Get(ctx)
		if e != nil || snap.Data()["record_audio_closed"] != true {
			t.Fatalf("audio left open: %v", e)
		}
	}
	python := func(id, s string) {
		put("users/owner/recording_facts/"+id, map[string]any{"state": s, "conversation_id": "capture", "engine": "python", "expires_at": time.Now().Add(time.Hour)})
	}

	record("first")
	state("open", "go")
	sealed()
	python("words", "words_saved")
	state("words_saved", "python")
	python("card", "visible")
	state("visible", "python")
	if rows := claim(); len(rows) != 0 {
		t.Fatal("claimed a finished recording")
	}

	record("late")
	state("words_saved", "go")
	sealed()
	state("sealed", "go")
	python("new card", "visible")
	state("visible", "python")
}
