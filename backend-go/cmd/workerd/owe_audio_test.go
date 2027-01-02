package main

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

func (f sessionAudioFixture) owe(ctx context.Context, out io.Writer, args ...string) error {
	return runOweAudio(ctx, append([]string{"--window=336h"}, args...), envLookup(map[string]string{"DATABASE_URL": f.pool.Config().ConnString(), "GO_BATCH_SAVE_SESSION_AUDIO": "pull"}), out)
}

func (f sessionAudioFixture) repair(args ...string) (sessionstore.AudioReport, time.Time) {
	f.t.Helper()
	var buf bytes.Buffer
	if err := f.owe(f.t.Context(), &buf, args...); err != nil {
		f.t.Fatalf("%v %s", err, buf.String())
	}
	if strings.Contains(buf.String(), "private") {
		f.t.Fatal("identifier disclosed")
	}
	var report sessionstore.AudioReport
	var stamp time.Time
	for line := range bytes.SplitSeq(bytes.TrimSpace(buf.Bytes()), []byte("\n")) {
		if bytes.Contains(line, []byte(`"total"`)) {
			if err := json.Unmarshal(line, &report); err != nil {
				f.t.Fatal(err)
			}
		}
		if bytes.Contains(line, []byte(`"run_stamp"`)) {
			var v map[string]time.Time
			if err := json.Unmarshal(line, &v); err != nil {
				f.t.Fatal(err)
			}
			stamp = v["run_stamp"]
		}
	}
	return report, stamp
}

func (f sessionAudioFixture) mark(id string) *time.Time {
	f.t.Helper()
	var v *time.Time
	if err := f.pool.QueryRow(f.t.Context(), "SELECT audio_retry_at FROM sessions WHERE session_id=$1", id).Scan(&v); err != nil {
		f.t.Fatal(err)
	}
	return v
}

func TestOweAudio(t *testing.T) {
	t.Parallel()
	f := oweFixture(t)
	for _, id := range []string{"a", "z", "b"} {
		f.seed("private-owner", id, "private-"+id, 2)
	}
	f.exec("UPDATE session_chunks SET object_generation=$1 WHERE session_id='z'", f.now.Add(-6*24*time.Hour).UnixMicro())
	f.exec("UPDATE sessions SET last_result_at=$1", f.now.Add(-48*time.Hour))
	r, stamp := f.repair()
	if r.Total != (sessionstore.AudioCounts{Sessions: 3, Pieces: 6, People: 1}) || len(r.Publish) != 14 || r.Publish[f.now.Add(-48*time.Hour).UTC().Format(time.DateOnly)].Sessions != 3 || len(r.Expiry) == 0 || r.Rows < 6 || !stamp.IsZero() || f.mark("z") != nil {
		t.Fatalf("dry run %+v", r)
	}
	r, _ = f.repair("--expires-before", f.now.Format(time.RFC3339))
	if r.Total.Sessions != 0 || r.Skipped["after_cutoff"] != 6 {
		t.Fatal(r)
	}
	_, first := f.repair("--apply", "--max", "1")
	if first.IsZero() || f.mark("z") == nil || !f.mark("z").Equal(first) || f.mark("a") != nil || f.mark("b") != nil {
		t.Fatal("wrong first step")
	}
	_, second := f.repair("--apply")
	r, _ = f.repair("--apply")
	if r.Total.Sessions != 0 || r.Skipped["marked"] != 6 || !f.mark("z").Equal(first) || !f.mark("a").Equal(second) {
		t.Fatal("rerun clobbered mark")
	}
	claims, _, err := f.s.ClaimAudio(t.Context(), time.Now(), 1)
	if err != nil || len(claims) != 1 {
		t.Fatal(claims, err)
	}
	lease := f.mark(claims[0].ID)
	f.repair("--undo", second.Format(time.RFC3339Nano))
	f.repair("--undo", first.Format(time.RFC3339Nano))
	for _, id := range []string{"z", "a", "b"} {
		if got := f.mark(id); id == claims[0].ID && (got == nil || !got.Equal(*lease)) || id != claims[0].ID && got != nil {
			t.Fatal("undo crossed claim or missed mark")
		}
	}
}

func TestOweAudioSkips(t *testing.T) {
	t.Parallel()
	f := oweFixture(t)
	for id, sql := range map[string]string{
		"deleted":  "UPDATE sessions SET deleted_at=now() WHERE session_id=$1",
		"blocked":  "INSERT INTO session_record_retention(uid,conversation_id,blocked) VALUES ($1,$1,true)",
		"erasing":  "UPDATE session_chunks SET staging_purge_at=now() WHERE session_id=$1",
		"purge":    "INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ($1,$1)",
		"owner":    "INSERT INTO session_privacy_purges(uid) VALUES ($1)",
		"refused":  "INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ($1,now(),2,'',true,false)",
		"storage":  "INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting,purge_staging) VALUES ($1,now(),2,'',false,false,true)",
		"off":      "UPDATE session_chunks SET audio_state='sync_off' WHERE session_id=$1",
		"row":      "UPDATE session_chunks SET audio_state='row_sync_off' WHERE session_id=$1",
		"saved":    "UPDATE session_chunks SET audio_state='saved' WHERE session_id=$1",
		"expired":  "UPDATE session_chunks SET received_at=now()-interval '14 days' WHERE session_id=$1",
		"other":    "UPDATE sessions SET kind='native_record' WHERE session_id=$1",
		"no-card":  "UPDATE sessions SET conversation_id=NULL WHERE session_id=$1",
		"new":      "UPDATE session_chunks SET result_revision=4 WHERE session_id=$1",
		"retry":    "UPDATE session_chunks SET metadata=jsonb_build_object('phone_retry_blocked',true) WHERE session_id=$1",
		"gone":     "UPDATE session_chunks SET object_uri=NULL,object_generation=NULL WHERE session_id=$1",
		"conflict": "UPDATE session_chunks SET audio_state='conflict' WHERE session_id=$1",
	} {
		f.seed(id, id, id, 1)
		f.exec(sql, id)
	}
	r, _ := f.repair("--apply")
	if r.Total.Pieces != 0 || r.Skipped["deleted"] != 2 || r.Skipped["erasing"] != 2 || r.Skipped["refused"] != 2 || r.Skipped["storage_off"] != 1 || r.Pieces != 11 || r.Skipped["unavailable"] != 3 || r.Skipped["settled"] != 1 {
		t.Fatalf("%+v", r)
	}
}

func TestOweAudioRefuses(t *testing.T) {
	t.Parallel()
	for _, mode := range []string{"", "on", "private"} {
		var buf bytes.Buffer
		err := runOweAudio(t.Context(), nil, envLookup(map[string]string{"GO_BATCH_SAVE_SESSION_AUDIO": mode}), &buf)
		if err == nil || !strings.Contains(err.Error(), "off or pull") || buf.Len() != 0 {
			t.Fatal(err)
		}
	}
	for _, arg := range []string{"--private", "--max=-1", "--batch=201", "--pause=-1s", "--expires-before=private", "--undo=private", "--apply --resume=private", "--from=private", "--window=0", "--window=1ns", "--from=2026-01-01T00:00:00Z --undo=2026-01-01T00:00:00Z"} {
		if _, err := oweFlags(strings.Fields(arg)); err == nil || strings.Contains(err.Error(), "private") {
			t.Fatal(err)
		}
	}
}

func oweFixture(t *testing.T) sessionAudioFixture {
	t.Helper()
	f := newSessionAudioFixture(t)
	f.exec(`INSERT INTO queue_tenants(uid) VALUES ('past');
 INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s)
 SELECT 'past',i::text,1,2 FROM generate_series(1,1024) i;
 INSERT INTO session_chunks(uid,session_id,chunk_key,state,capture_start_s,capture_end_s)
 SELECT 'past','1',i::text,'complete',1,2 FROM generate_series(1,1024) i;
 ANALYZE sessions; ANALYZE session_chunks`)
	return f
}

// Exercise real writers between committed batches.
type oweOutput func([]byte)

func (w oweOutput) Write(p []byte) (int, error) { w(p); return len(p), nil }

func TestOweAudioPublishClaimAndStop(t *testing.T) {
	t.Parallel()
	f := oweFixture(t)
	for _, id := range []string{"first", "published", "erased", "last"} {
		f.seed("owner", id, id, 1)
	}
	f.exec("UPDATE session_chunks SET received_at=now()-interval '1 day' WHERE session_id='first'")
	ctx, stop := context.WithCancel(t.Context())
	defer stop()
	var claimed *time.Time
	err := f.owe(ctx, oweOutput(func(p []byte) {
		if bytes.Contains(p, []byte(`"run_stamp"`)) {
			f.publish("published", 4)
			f.exec("UPDATE session_chunks SET staging_purge_at=now() WHERE session_id='erased'")
		}
		if bytes.Contains(p, []byte(`"changed":1`)) {
			claims, _, e := f.s.ClaimAudio(t.Context(), time.Now(), 2)
			if e != nil || len(claims) != 2 {
				t.Fatal(claims, e)
			}
			claimed = f.mark("published")
			stop()
		}
	}), "--apply", "--batch", "1")
	if err == nil || claimed == nil || !claimed.After(f.now) || f.mark("last") != nil {
		t.Fatal("did not stop after first batch")
	}
	r, _ := f.repair("--apply")
	if !f.mark("published").Equal(*claimed) || f.mark("erased") != nil || f.mark("last") == nil || r.Total.Sessions != 1 {
		t.Fatal("incorrect restart")
	}
}

func TestOweAudioRecheck(t *testing.T) {
	t.Parallel()
	f := oweFixture(t)
	for _, id := range []string{"first", "a", "b", "c", "d", "e", "prior"} {
		f.seed("owner", id, id, 1)
	}
	f.exec("UPDATE session_chunks SET received_at=now()-interval '5 days' WHERE session_id='b'; UPDATE session_chunks SET received_at=now()-interval '6 days' WHERE session_id='first'")
	var lease *time.Time
	err := f.owe(t.Context(), oweOutput(func(p []byte) {
		if bytes.Contains(p, []byte(`"changed":1`)) && lease == nil {
			f.exec("UPDATE sessions SET audio_retry_at=now()+interval '1 hour' WHERE session_id='first'")
			f.publish("a", 4)
			if !f.mark("a").Equal(f.now) {
				t.Fatal("publication did not mark")
			}
			f.publish("b", 4)

			claims, _, e := f.s.ClaimAudio(t.Context(), time.Now(), 1)
			if e != nil || len(claims) != 1 || claims[0].ID != "b" {
				t.Fatal(claims, e)
			}
			lease = f.mark("b")
			f.exec("UPDATE session_chunks SET staging_purge_at=now() WHERE session_id='c'")
			f.exec("UPDATE sessions SET deleted_at=now() WHERE session_id='d'")
			f.exec("UPDATE session_chunks SET audio_state='saved' WHERE session_id='e'")
			f.exec("UPDATE session_chunks SET settled_at='2026-12-23 04:28Z' WHERE session_id='prior'")
		}
	}), "--apply", "--batch=1")
	if err != nil || lease == nil || !f.mark("b").Equal(*lease) || !f.mark("a").Equal(f.now) || f.mark("c") != nil || f.mark("d") != nil || f.mark("e") != nil || f.mark("prior") != nil {
		t.Fatal("stale discovery", err)
	}
}

func TestOweAudioLockWait(t *testing.T) {
	f := oweFixture(t)
	f.seed("private", "private", "private", 1)
	tx, err := f.pool.Begin(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if _, err = tx.Exec(t.Context(), "SELECT FROM sessions WHERE uid='private' FOR NO KEY UPDATE"); err != nil {
		t.Fatal(err)
	}
	start := time.Now()
	var out bytes.Buffer
	err = f.owe(t.Context(), &out, "--apply")
	elapsed := time.Since(start)
	if rollbackErr := tx.Rollback(t.Context()); rollbackErr != nil {
		t.Fatal(rollbackErr)
	}
	if err == nil || strings.Contains(err.Error()+out.String(), "private") || elapsed < 1900*time.Millisecond || elapsed >= 5*time.Second || f.mark("private") != nil {
		t.Fatal("lock timeout", elapsed, err)
	}
}

func TestOweAudioWindows(t *testing.T) {
	t.Parallel()
	f := oweFixture(t)
	start := f.now.UTC().Add(-3 * time.Minute)
	edge := start.Add(time.Minute)
	for _, id := range []string{"first", "a", "b", "later"} {
		f.seed("private", id, id, 1)
	}
	f.exec("UPDATE session_chunks SET received_at=$1", edge)
	f.exec("UPDATE session_chunks SET received_at=$1 WHERE session_id='later'", edge.Add(time.Minute))
	f.exec(`INSERT INTO session_chunks(uid,session_id,chunk_key,state,capture_start_s,capture_end_s,received_at,result,object_uri,object_generation)
 VALUES('private','first','prior','complete',1,2,$1,'{}','gs://test',1)`, edge.Add(-time.Microsecond))
	from := start.Format(time.RFC3339Nano)
	r, _ := f.repair("--from", from, "--window=1m")
	if r.Total != (sessionstore.AudioCounts{Sessions: 4, Pieces: 5, People: 1}) || r.Pieces != 5 {
		t.Fatal(r)
	}
	r, _ = f.repair("--from", edge.Format(time.RFC3339Nano), "--window=1m")
	if r.Total.Pieces != 4 || r.Total.Sessions != 4 {
		t.Fatal(r)
	}
	r, stamp := f.repair("--from", from, "--window=1m", "--apply", "--max=2")
	if r.Changed != 2 || r.Pieces != 4 || !r.Next.Equal(edge) || f.mark("first") == nil || f.mark("later") != nil || (f.mark("a") == nil) == (f.mark("b") == nil) {
		t.Fatal(r)
	}
	r, second := f.repair("--apply", "--from", r.Next.Format(time.RFC3339Nano), "--window=1m")
	if r.Changed != 2 || r.Skipped["marked"] != 2 || len(r.Marked) != 1 || !f.mark("first").Equal(stamp) || !f.mark("later").Equal(second) {
		t.Fatal(r)
	}
	f.repair("--undo", stamp.Format(time.RFC3339Nano))
	if got := f.mark("later"); f.mark("first") != nil || got == nil || !got.Equal(second) {
		t.Fatal("undo changed the wrong run")
	}
}

func TestOweAudioCredentials(t *testing.T) {
	t.Parallel()
	var buf bytes.Buffer
	err := runOweAudio(t.Context(), nil, envLookup(map[string]string{"DATABASE_URL": "postgres://login:private%ZZ@localhost/db", "GO_BATCH_SAVE_SESSION_AUDIO": "off"}), &buf)
	if err == nil || strings.Contains(err.Error()+buf.String(), "private") {
		t.Fatal("unsafe database error")
	}
}

func TestOweAudioProgress(t *testing.T) {
	t.Parallel()
	o, err := oweFlags(nil)
	if err != nil || o.window != time.Minute || o.pause != 0 || o.batch != 200 {
		t.Fatal(o, err)
	}
	tick := make(chan time.Time, 1)
	tick <- time.Now()
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	o.pause = time.Minute
	var buf bytes.Buffer
	out := json.NewEncoder(oweOutput(func(p []byte) {
		buf.Write(p)
		cancel()
	}))
	err = o.wait(ctx, tick, time.Now().Add(-time.Minute), &sessionstore.AudioReport{Pieces: 17, Next: time.Date(2026, 12, 28, 12, 0, 0, 0, time.UTC)}, out)
	if err == nil || !strings.Contains(buf.String(), `"next":"2026-12-28T12:00:00Z"`) || !strings.Contains(buf.String(), `"pieces_read":17`) || !strings.Contains(buf.String(), `"elapsed_seconds":`) {
		t.Fatal(err, buf.String())
	}
}

func TestOweAudioSettlementBoundary(t *testing.T) {
	t.Parallel()
	f := oweFixture(t)
	cut := time.Date(2026, 12, 23, 4, 29, 0, 0, time.UTC)
	f.seed("private", "before", "before", 1)
	f.seed("private", "at", "at", 1)
	f.exec("UPDATE session_chunks SET settled_at=$1 WHERE session_id='before'", cut.Add(-time.Microsecond))
	f.exec("UPDATE session_chunks SET settled_at=$1 WHERE session_id='at'", cut)
	r, _ := f.repair()
	if r.Skipped["copy_not_kept"] != 1 || r.Total.Pieces != 1 {
		t.Fatal(r)
	}
	r, stamp := f.repair("--apply")
	if r.Skipped["copy_not_kept"] != 1 || r.Changed != 1 || f.mark("before") != nil || f.mark("at") == nil || !f.mark("at").Equal(stamp) {
		t.Fatal(r)
	}
}
