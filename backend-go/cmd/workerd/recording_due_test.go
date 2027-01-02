package main

import (
	"io"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
)

func TestProducerPodList(t *testing.T) {
	t.Parallel()
	const valid = `{"kind":"PodList","apiVersion":"v1","metadata":{"resourceVersion":"5"},"items":[{"metadata":{"name":"worker","namespace":"prod"}}]}`
	for _, x := range []struct {
		code int
		body string
		age  time.Duration
		ok   bool
	}{
		{200, valid, 0, true}, {503, valid, 0, false}, {200, valid, time.Minute, false}, {200, valid[:32], 0, false},
		{200, strings.Replace(valid, `"resourceVersion"`, `"continue":"next","resourceVersion"`, 1), 0, false},
		{200, strings.Replace(valid, `"resourceVersion"`, `"remainingItemCount":1,"resourceVersion"`, 1), 0, false},
	} {
		_, e := decodePods(&http.Response{StatusCode: x.code, Body: io.NopCloser(strings.NewReader(x.body))}, "prod", time.Now().Add(-x.age))
		if (e == nil) != x.ok {
			t.Fatalf("unexpected proof %v", e)
		}
	}
}

func TestRecordingImportRestart(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	ctx := t.Context()
	put := func(path string, f recordingDoc) {
		t.Helper()
		if _, e := b.Raw.Doc(path).Set(ctx, f); e != nil {
			t.Fatal(e)
		}
	}
	put("users/u", recordingDoc{"private_cloud_sync_enabled": true})
	now := time.Now().UTC()
	for _, id := range []string{"a", "b", "c"} {
		put("users/u/conversations/"+id, recordingDoc{"recording": true, "status": "in_progress", "private_cloud_sync_enabled": true, "started_at": now.Add(-2 * time.Hour), "finished_at": now.Add(-95 * time.Minute)})
	}
	run := func(id string, want bool, args ...string) {
		t.Helper()
		opt, e := recordingFlags(args)
		if e != nil {
			t.Fatal(e)
		}
		got, e := importOrphan(ctx, b.Store, "u", id, now.Add(-24*time.Hour), opt)
		if e != nil || got != want {
			t.Fatalf("import %v want %v err=%v", got, want, e)
		}
	}
	run("a", true)
	if b.Exists(t, "recording_maintenance/sca11601-import") {
		t.Fatal("dry run wrote")
	}
	run("a", true, "--apply")
	run("a", false, "--apply")
	for _, k := range []string{"paused", "guarded"} {
		put("users/u/conversation_v3_leases/builder", recordingDoc{k: true})
		run("b", false, "--apply")
	}
	put("users/u/conversation_v3_leases/builder", recordingDoc{"paused": false})
	run("b", true, "--apply")
	run("c", false, "--apply", "--max-usd", "50", "--since", "14d")
	if _, e := recordingFlags([]string{"--max-usd", "51"}); e == nil {
		t.Fatal("budget raised")
	}
}

func TestRepair10783Twice(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	ctx := t.Context()
	dsn := pgtest.New(t)
	conn, e := pgx.Connect(ctx, dsn)
	if e != nil {
		t.Fatal(e)
	}
	defer closeConn(ctx, conn)
	if _, e = conn.Exec(ctx, `CREATE TABLE sessions(uid text,conversation_id text,session_id text,revision bigint,flushed bigint,dirty_since timestamptz,deleted_at timestamptz);
 CREATE TABLE session_chunks(uid text,session_id text,state text);
 INSERT INTO sessions VALUES('u','r','s',1,1,NULL,NULL);
 INSERT INTO session_chunks VALUES('u','s','complete')`); e != nil {
		t.Fatal(e)
	}
	put := func(path string, f recordingDoc) {
		t.Helper()
		if _, err := b.Raw.Doc(path).Set(ctx, f); err != nil {
			t.Fatal(err)
		}
	}
	put("users/u", recordingDoc{"private_cloud_sync_enabled": true})
	job := recordingDoc{"uid": "u", "conversation_id": "r", "status": "dead_letter", "last_failure_code": "processing_failed", "finalization_revision": 1}
	put("conversation_finalization_jobs/j", job)
	start := time.Now().Add(-120 * time.Hour)
	end := start.Add(time.Minute)
	put("users/u/conversations/r", recordingDoc{"started_at": start, "finished_at": end, "finalization_status": "dead_letter", "finalization_job_id": "j", "finalization_revision": 1, "sync_batch_session_id": "s", "sync_batch_session_revision": 1, "recording": true, "record_lane_owner": "batch_live_v1", "record_audio_closed": true, "private_cloud_sync_enabled": true, "server_batch_only": true, "listen_batch_producer": recordingDoc{"version": 1}, "has_content": true, "status": "completed", "claims": []any{recordingDoc{"conversation_id": "card"}}})
	put("users/u/conversations/card", recordingDoc{"started_at": start, "finished_at": end, "v3_recording_ids": []string{"r"}, "v3_derived": true, "v3_process_failed": true, "v3_process_failure_reason": "transcription"})
	env := map[string]string{
		"OMI_ENV_STAGE": "dev", "FIRESTORE_PROJECT": strings.Split(b.Raw.Doc("users/u").Path, "/")[1],
		"FIRESTORE_EMULATOR_HOST": docstoretest.Host(), "DATABASE_URL": dsn,
		"GO_RECORD_SEAL": "true", "GO_RECORDING_SHADOW": "true",
	}
	updated := func(path string) time.Time {
		t.Helper()
		snap, err := b.Raw.Doc(path).Get(ctx)
		if err != nil {
			t.Fatal(err)
		}
		return snap.UpdateTime
	}
	const source, card, deadLetter = "users/u/conversations/r", "users/u/conversations/card", "conversation_finalization_jobs/j"
	originalJob := updated(deadLetter)
	for i, want := range []string{`{"eligible":1,"scanned":1}`, `{"committed":1,"eligible":1,"scanned":1}`, `{"scanned":1}`} {
		beforeSource, beforeCard := updated(source), updated(card)
		args := []string{"repair-10783"}
		if i > 0 {
			args = append(args, "--apply")
		}
		var out strings.Builder
		if err := recordingMaintenance(ctx, args, envLookup(env), &out); err != nil || strings.TrimSpace(out.String()) != want {
			t.Fatalf("pass %d output=%q error=%v", i, out.String(), err)
		}
		if !updated(deadLetter).Equal(originalJob) {
			t.Fatalf("pass %d modified the dead letter", i)
		}
		if i != 1 && (!updated(source).Equal(beforeSource) || !updated(card).Equal(beforeCard)) {
			t.Fatalf("pass %d unexpectedly wrote a repair", i)
		}
	}
	snap, e := b.Raw.Doc(card).Get(ctx)
	if e != nil || snap.Data()["v3_quiet_repair"] != true || snap.Data()["v3_process_pending"] != true {
		t.Fatal("missing quiet repair")
	}
}
