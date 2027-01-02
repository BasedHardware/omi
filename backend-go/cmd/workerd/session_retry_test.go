package main

import (
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestRecordingHeldThenFailedActivity(t *testing.T) {
	t.Parallel()
	f, wire := closedUpload(t, false)
	f.store.RecordingReads = true
	f.runtime.writer.RecordingReads = true
	f.holdForAllowance(wire)
	ctx := t.Context()
	if err := f.pool.QueryRow(ctx, "SELECT session_id FROM sessions").Scan(&f.sid); err != nil {
		t.Fatal(err)
	}
	targets, err := f.store.PublicationTargets(ctx, time.Now(), 10)
	if err != nil || len(targets) == 0 {
		t.Fatal(targets, err)
	}
	publish := func() map[string]any {
		t.Helper()
		if err := f.publishExternal(f.runtime.writer); err != nil {
			t.Fatal(err)
		}
		doc, err := f.db.Raw.Doc("users/" + f.uid + "/conversations/" + f.sid).Get(ctx)
		if err != nil {
			t.Fatal(err)
		}
		return doc.Data()
	}
	if row := publish(); row["transcription_admission"] != "allowance_held" {
		t.Fatal("missing hold", row["go_recording_state"])
	}
	f.expireHeld()
	if row := publish(); row["status"] != "completed" || row["tile_state"] != "failed" || row["home_step"] != "failed" || row["allowance_held"] != false {
		t.Fatal("failed state", row["go_recording_state"])
	}
	if f.count("SELECT count(*) FROM recordings WHERE state='failed' AND engine='go'") != 1 {
		t.Fatal("no failure checkpoint")
	}

	f.store.Plans = &sessionstore.PlanReader{Docs: f.db.Store, Clock: clock.System{}}
	client := sessionAudioFixture{t: t, mux: http.NewServeMux(), now: time.Now()}
	handler := sessionHTTP{queue: f.queue, store: f.store, secret: []byte(strings.Repeat("s", 32)), clock: clock.System{}, retryWriter: f.runtime.writer, retryEnabled: true, retrySeconds: 3600}
	handler.mountRetry(client.mux)
	body := `{"conversation_id":"` + f.sid + `"}`
	if code, _ := client.raw(f.uid, sessionRetryPath, body); code != 409 {
		t.Fatal("expired", code)
	}
	if _, err := f.db.Raw.Doc("users/"+f.uid+"/conversations/"+f.sid).Set(ctx, map[string]any{"deleted": true}); err != nil {
		t.Fatal(err)
	}
	if code, _ := client.raw(f.uid, sessionRetryPath, body); code != 404 {
		t.Fatal("deleted", code)
	}
}
