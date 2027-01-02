package main

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	dto "github.com/prometheus/client_model/go"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// deletedWriter answers as workers did before an account deletion became retryable: the owner
// fence looked like a deleted conversation.
type deletedWriter struct{ session.ConversationWriter }

func (deletedWriter) Flush(context.Context, queue.Admitting, session.Session, []session.Chunk) error {
	return session.ErrDeleted
}

func metricValue(t *testing.T, m prometheus.Metric) float64 {
	t.Helper()
	var out dto.Metric
	if err := m.Write(&out); err != nil {
		t.Fatal(err)
	}
	return out.GetGauge().GetValue() + out.GetCounter().GetValue()
}

func graceKey(letter string) string { return strings.Repeat(letter, 64) }

// openGraceFixture marks a live conversation's session deleted while its owner's account deletion
// can still be cancelled. Chunks: a done and unpublished, b waiting with its audio, c waiting
// without it, d failed before the marking, e waiting under a Python journal, f settled after it.
func openGraceFixture(t *testing.T) *holdFixture {
	t.Helper()
	ctx := t.Context()
	f := openHoldFixture(t)
	f.exec("DELETE FROM session_privacy_purges; DELETE FROM session_chunks; DELETE FROM sessions")
	if _, err := f.db.Raw.Doc("users/owner/conversations/conv").Set(ctx, map[string]any{"sync_batch_session_id": "s"}); err != nil {
		t.Fatal(err)
	}
	f.exec(`INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed,dirty_since,last_result_at)
		VALUES ('owner','s','conv',1,20,1,0,now()-interval '1 day',now()-interval '1 day')`)
	f.objects = map[string]bool{}
	for i, letter := range []string{"a", "b", "c", "d", "e"} {
		state, settled, result, metadata := "pending", "NULL", "NULL", "{}"
		switch letter {
		case "a":
			state, settled, result = "complete", "now()-interval '1 day'", `'{"text":"kept"}'`
		case "d":
			state, settled = "failed", "now()-interval '1 day'"
		case "e":
			metadata = `{"journal_content":"content"}`
		}
		if letter != "c" {
			f.objects[graceKey(letter)+"/audio"] = true
		}
		f.exec(fmt.Sprintf(`INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,object_uri,object_generation,
				settled_at,result,result_revision,metadata,attempts)
			VALUES ('owner','%[1]s','s',%[2]d,%[2]d+1,'%[3]s','gpu','gs://fixture/%[4]s%[1]s/audio',7,%[5]s,%[6]s,CASE WHEN '%[3]s'='complete' THEN 1 END,'%[7]s',1)`,
			graceKey(letter), i+1, state, stagingRoot, settled, result, metadata))
	}
	f.db.Mark(t, "owner", map[string]any{"wipe_status": "pending_deletion"})
	err := f.purger.queue.Tenant(ctx, "owner", func(scope *queue.Scope) error {
		return f.sessions.Publish(ctx, scope.Admitting(), "s", time.Now().Add(time.Hour), deletedWriter{})
	})
	if err != nil {
		t.Fatal(err)
	}
	f.exec(fmt.Sprintf(`INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,settled_at,result,metadata,paid)
		VALUES ('owner','%s','s',6,7,'complete','modulate',clock_timestamp(),'{"text":"late"}','{}',true)`, graceKey("f")))
	if got := f.states(); got != "a:complete b:failed c:failed d:failed e:failed f:complete" || f.one("SELECT count(*) FROM session_privacy_purges WHERE inferred") != 1 {
		t.Fatalf("marking changed: %s", got)
	}
	return f
}

func (f *holdFixture) states() string {
	f.t.Helper()
	var states string
	if err := f.pool.QueryRow(f.t.Context(), "SELECT COALESCE(string_agg(left(chunk_key,1)||':'||state,' ' ORDER BY chunk_key),'') FROM session_chunks").Scan(&states); err != nil {
		f.t.Fatal(err)
	}
	return states
}

func (f *holdFixture) one(sql string) int {
	f.t.Helper()
	var n int
	if err := f.pool.QueryRow(f.t.Context(), sql).Scan(&n); err != nil {
		f.t.Fatal(err)
	}
	return n
}

// waits runs passes that must neither erase nor report a failure.
func (f *holdFixture) waits(reason sessionprivacy.WaitReason) {
	f.t.Helper()
	objects, states := len(f.objects), f.states()
	for range 3 {
		if err := f.pass(); err != nil {
			f.t.Fatal(err)
		}
	}
	if len(f.objects) != objects || f.states() != states || f.one("SELECT count(*) FROM session_privacy_purges WHERE wait_reason='"+string(reason)+"'") != 1 {
		f.t.Fatalf("purge did not wait as %s: %d objects, %s", reason, len(f.objects), f.states())
	}
	if age := metricValue(f.t, f.purger.age); age != 0 {
		f.t.Fatalf("a correct wait raised the late purge age: %v", age)
	}
	if rows := metricValue(f.t, f.purger.rows.WithLabelValues("conversation", string(reason))); rows != 1 {
		f.t.Fatalf("%s rows = %v", reason, rows)
	}
}

func (f *holdFixture) finishes() {
	f.t.Helper()
	for range 3 {
		if err := f.pass(); err != nil {
			f.t.Fatal(err)
		}
	}
	if len(f.objects) != 0 || f.states() != "" || f.one("SELECT count(*) FROM session_privacy_purges WHERE finished_at IS NULL") != 0 {
		f.t.Fatalf("purge did not finish: %d objects, %s", len(f.objects), f.states())
	}
}

func TestGracePurgeThenCancelKeepsEverything(t *testing.T) {
	t.Parallel()
	f := openGraceFixture(t)
	f.waits(sessionprivacy.WaitOwnerDeleting)
	f.db.Mark(t, "owner", map[string]any{"wipe_status": "cancelled"})
	f.waits(sessionprivacy.WaitRestore)
	// The wait must not refuse the owner's other recordings.
	for start, want := range map[float64]error{5: queue.ErrErased, 5000: nil} {
		err := f.purger.store.Admit(t.Context(), "owner", []sessionprivacy.Capture{{Start: start, End: start + 1}}, 120, func() error { return nil })
		if !errors.Is(err, want) {
			t.Fatalf("capture at %v = %v, want %v", start, err, want)
		}
	}
}

func TestGracePurgeThenWipeErases(t *testing.T) {
	t.Parallel()
	for name, wipe := range map[string]func(*holdFixture){
		"account notice": func(f *holdFixture) {
			notice := sessionprivacy.Notice{UID: "owner", Revision: time.Unix(1234, 0), Refused: true, Deleting: true}
			if err := f.purger.store.Apply(f.t.Context(), notice); err != nil {
				f.t.Fatal(err)
			}
		},
		"conversation deleted during grace": func(f *holdFixture) {
			if err := f.purger.store.EnqueueConversation(f.t.Context(), "owner", "conv"); err != nil {
				f.t.Fatal(err)
			}
		},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f := openGraceFixture(t)
			f.waits(sessionprivacy.WaitOwnerDeleting)
			wipe(f)
			f.finishes()
		})
	}
}

func TestErasedQueueFinishesTheRemainingPurge(t *testing.T) {
	t.Parallel()
	f := openGraceFixture(t)
	if err := f.purger.queue.EraseQueue(t.Context(), "owner"); err != nil {
		t.Fatal(err)
	}
	f.exec("INSERT INTO session_privacy_purges(uid,conversation_id,inferred) VALUES ('owner','conv',true) ON CONFLICT DO NOTHING")
	for range 3 {
		if err := f.pass(); err != nil {
			t.Fatal(err)
		}
	}
	if f.one("SELECT count(*) FROM session_privacy_purges WHERE finished_at IS NULL") != 0 {
		t.Fatal("a purge left after the account wipe never finished")
	}
}

// One owner's failing storage and another's hold must not stop later rows or later cleanups.
func TestStuckPurgeDoesNotStopLaterCleanup(t *testing.T) {
	t.Parallel()
	f := openHoldFixture(t)
	f.hold(holdDocument(true))
	broken, later := graceKey("b"), graceKey("c")
	f.exec(`INSERT INTO queue_tenants(uid) VALUES ('broken'),('later');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,deleted_at) VALUES ('broken','s','conv',1,20,now()),('later','s','conv',1,20,now());
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,settled_at,staging_purge_at,object_uri,object_generation) VALUES
			('broken','` + broken + `','s',1,2,'complete',now(),NULL,'gs://fixture/b',7),
			('later','` + later + `','s',1,2,'failed',now()-interval '9 days',now(),'gs://fixture/c',7);
		INSERT INTO session_privacy_purges(uid,conversation_id,fenced_at) VALUES ('broken','conv',now());
		UPDATE session_privacy_purges SET fenced_at=now(),enqueued_at=now()-interval '1 day'`)
	f.objects[broken+"/audio"], f.objects[later+"/audio"] = true, true
	eraser := f.purger.eraser()
	remove := eraser.Remove
	eraser.Remove = func(ctx context.Context, uid, chunk string) error {
		if uid == "broken" {
			return errors.New("synthetic storage failure")
		}
		return remove(ctx, uid, chunk)
	}
	f.exec("UPDATE session_privacy_purges SET retry_at=clock_timestamp()")
	if err := f.purger.store.PurgeDue(t.Context(), eraser); !errors.Is(err, sessionprivacy.ErrStorage) {
		t.Fatalf("storage failure was lost: %v", err)
	}
	if f.objects[later+"/audio"] || !f.objects[broken+"/audio"] || !f.objects[graceKey("a")+"/audio"] {
		t.Fatalf("remaining objects: %v", f.objects)
	}
	if err := f.purger.pass(t.Context()); err != nil {
		t.Fatalf("backed off rows ran again: %v", err)
	}
	for reason, want := range map[string]float64{"held": 1, "storage_error": 1, "unknown": 0} {
		if got := metricValue(t, f.purger.rows.WithLabelValues("conversation", reason)); got != want {
			t.Errorf("%s = %v, want %v", reason, got, want)
		}
	}
	if f.one(`SELECT count(*) FROM session_privacy_purges WHERE uid='owner' AND retry_at>clock_timestamp()+interval '50 minutes'`) != 1 {
		t.Error("a held purge is retried too often")
	}
}

// Transcribed chunks can keep their source audio. Every kind of erase must reach it.
func TestCompletedChunkAudioIsErasedAfterARefusal(t *testing.T) {
	t.Parallel()
	f := openHoldFixture(t)
	f.exec("DELETE FROM session_privacy_purges; UPDATE sessions SET deleted_at=NULL")
	f.hold(holdDocument(true))
	notice := sessionprivacy.Notice{UID: "owner", Revision: time.Unix(1234, 0), Refused: true, PurgeStaging: true}
	if err := f.purger.store.Apply(t.Context(), notice); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		if err := f.pass(); err != nil {
			t.Fatal(err)
		}
	}
	if len(f.objects) != 1 || f.one("SELECT count(*) FROM session_chunks WHERE staging_wait_reason='held' AND object_uri IS NOT NULL") != 1 {
		t.Fatal("refusal erased audio under a legal hold")
	}
	f.hold(holdDocument(false))
	if err := f.pass(); err != nil {
		t.Fatal(err)
	}
	if len(f.objects) != 0 || f.one("SELECT count(*) FROM session_chunks WHERE state='complete' AND object_uri IS NULL AND staging_purge_at IS NULL") != 1 {
		t.Fatal("refusal kept a completed chunk's audio")
	}
}
