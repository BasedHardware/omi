package sessionprivacy

import (
	"context"
	"crypto/sha256"
	"fmt"
	"maps"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Python projects both cloud sync off and E2EE as go_user_refused. Every
// session here is published and its chunks settled, and no notice arrives.
func TestRefreshFindsLostRefusalForRetainedAudio(t *testing.T) {
	s := openTestStore(t)
	docs := docstoretest.Open(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('sync-off'),('e2ee'),('failed'),('erased'),('allowed'),('expired'),('resent'),('locked'),('unlocked');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed)
			SELECT uid,'s','conv',1,2,1,1 FROM queue_tenants;
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,settled_at,object_uri,object_generation,received_at)
			SELECT uid,'chunk','s',1,2,
				CASE WHEN uid IN ('failed','locked','unlocked') THEN 'failed' ELSE 'complete' END,now(),'gs://fixture/'||uid,
				CASE uid WHEN 'resent' THEN (extract(epoch FROM now())*1000000)::bigint ELSE 7 END,
				CASE WHEN uid IN ('expired','resent') THEN now()-interval '23 days' WHEN uid='locked' THEN now()-interval '61 days' WHEN uid='unlocked' THEN now()-interval '63 days' WHEN uid='sync-off' THEN now()-interval '20 days' ELSE now() END FROM queue_tenants`); err != nil {
		t.Fatal(err)
	}
	for uid, refused := range map[string]bool{"sync-off": true, "e2ee": true, "failed": true, "locked": true, "resent": true, "erased": false, "allowed": false} {
		key := fmt.Sprintf("%x", sha256.Sum256([]byte(uid)))
		if _, err := docs.Raw.Collection(privacyCollection).Doc(key).Set(ctx, map[string]any{
			"go_revision": time.Unix(1234, 0), "go_owner_key": key, "go_user_refused": refused, "go_deleting": uid == "erased",
		}); err != nil {
			t.Fatal(err)
		}
	}
	selected := map[string]int{}
	for slice := range int64(refreshSlices) {
		var owners []string
		if err := s.pool.QueryRow(ctx, "SELECT COALESCE(array_agg(uid),'{}') FROM ("+refreshOwnersSQL+") q", slice, s.locked.From, s.locked.Until).Scan(&owners); err != nil {
			t.Fatal(err)
		}
		for _, uid := range owners {
			selected[uid]++
		}
	}
	// Audio past the bucket's age rule costs no read, or past the end of a lock when it expired while it waited for minutes.
	// A new copy of an old upload is not past it.
	if !maps.Equal(selected, map[string]int{"sync-off": 1, "e2ee": 1, "failed": 1, "locked": 1, "resent": 1, "erased": 1, "allowed": 1}) {
		t.Fatalf("reads in one cycle = %v", selected)
	}
	staged := map[string]bool{"sync-off": true, "e2ee": true, "failed": true, "locked": true, "resent": true, "erased": true, "allowed": true}
	for slice := range int64(refreshSlices) {
		if err := s.refreshSlice(ctx, docs.Store, slice); err != nil {
			t.Fatal(err)
		}
		if _, err := s.Purge(ctx, noHold(func(_ context.Context, uid, _ string) error {
			delete(staged, uid)
			return nil
		})); err != nil {
			t.Fatal(err)
		}
	}
	if left := slices.Collect(maps.Keys(staged)); !slices.Equal(left, []string{"allowed"}) {
		t.Fatalf("audio left after one cycle = %v", left)
	}
	var again int
	for slice := range int64(refreshSlices) {
		var n int
		if err := s.pool.QueryRow(ctx, "SELECT count(*) FROM ("+refreshOwnersSQL+") q WHERE uid<>'allowed'", slice, s.locked.From, s.locked.Until).Scan(&n); err != nil {
			t.Fatal(err)
		}
		again += n
	}
	if again != 0 {
		t.Fatalf("refused owners with nothing left to purge were read %d times", again)
	}
}

// A payment can reopen an expired copy that is locked in the bucket. Then the row is no longer failed,
// and the lock still keeps the sound, so a lost refusal is looked for as long as before.
func TestRefreshFindsLostRefusalForLockedAudioThatWasPaidFor(t *testing.T) {
	s := openTestStore(t)
	docs := docstoretest.Open(t)
	ctx := t.Context()
	if s.locked != session.LockedInDecember() {
		t.Fatalf("a real store looks at %v", s.locked)
	}
	// Match the database fixture's UTC days even when the host crosses a DST boundary.
	from := time.Now().UTC().AddDate(0, 0, -61).Truncate(time.Microsecond)
	s.locked = session.LockedUploads{From: from, Until: from.Add(time.Hour)}
	run := func(query string, args ...any) {
		t.Helper()
		if _, err := s.pool.Exec(ctx, query, args...); err != nil {
			t.Fatal(err)
		}
	}
	for uid, copied := range map[string]struct {
		written  time.Time
		received time.Duration // after the copy was written
		state    string
	}{
		"expired":             {from, 0, "failed"},
		"paid":                {from, 0, "complete"},
		"paid, last":          {s.locked.Until.Add(-time.Microsecond), 0, "complete"},
		"paid, reused copy":   {from, 48 * time.Hour, "complete"},
		"paid, no generation": {time.UnixMicro(7), from.Add(time.Minute).Sub(time.UnixMicro(7)), "complete"},
		"silent":              {from, 0, "silent"},
		"written before":      {from.Add(-time.Microsecond), 48 * time.Hour, "complete"},
		"written after":       {s.locked.Until, 0, "complete"},
	} {
		run(`INSERT INTO queue_tenants(uid) VALUES ($1)`, uid)
		run(`INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed) VALUES ($1,'s','conv',1,2,1,1)`, uid)
		run(`INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,settled_at,object_uri,object_generation,received_at)
			VALUES ($1,'chunk',CASE WHEN $2<>'silent' THEN 's' END,1,2,$2,now(),'gs://fixture/x',$3,$4)`, uid, copied.state, copied.written.UnixMicro(), copied.written.Add(copied.received))
	}
	looked := func() []string {
		t.Helper()
		var found []string
		for slice := range int64(refreshSlices) {
			var owners []string
			if err := s.pool.QueryRow(ctx, "SELECT COALESCE(array_agg(uid),'{}') FROM ("+refreshOwnersSQL+") q", slice, s.locked.From, s.locked.Until).Scan(&owners); err != nil {
				t.Fatal(err)
			}
			found = append(found, owners...)
		}
		slices.Sort(found)
		return slices.Compact(found) // Every slice looks for waiting audio.
	}
	locked := []string{"expired", "paid", "paid, last", "paid, no generation", "paid, reused copy", "silent"}
	if got := looked(); !slices.Equal(got, locked) {
		t.Fatalf("looked for = %q", got)
	}
	// The expired one is reopened and transcribed. Then its owner refuses, and the notice is lost.
	for _, state := range []string{"pending", "complete"} {
		run(`UPDATE session_chunks SET state=$1 WHERE uid='expired'`, state)
		if got := looked(); !slices.Equal(got, locked) {
			t.Fatalf("looked for while it is %s = %q", state, got)
		}
	}
	for _, uid := range []string{"expired", "paid"} {
		key := fmt.Sprintf("%x", sha256.Sum256([]byte(uid)))
		if _, err := docs.Raw.Collection(privacyCollection).Doc(key).Set(ctx, map[string]any{
			"go_revision": time.Unix(1234, 0), "go_owner_key": key, "go_user_refused": true, "go_deleting": false,
		}); err != nil {
			t.Fatal(err)
		}
	}
	var gone []string
	for slice := range int64(refreshSlices) {
		if err := s.refreshSlice(ctx, docs.Store, slice); err != nil {
			t.Fatal(err)
		}
	}
	for range 3 {
		if _, err := s.Purge(ctx, noHold(func(_ context.Context, uid, _ string) error {
			gone = append(gone, uid)
			return nil
		})); err != nil {
			t.Fatal(err)
		}
	}
	slices.Sort(gone)
	if !slices.Equal(gone, []string{"expired", "paid"}) {
		t.Fatalf("erased = %q", gone)
	}
	// Two days on, every lock is over.
	run(`UPDATE session_chunks SET object_generation=GREATEST(object_generation-172800000000,1),received_at=received_at-interval '2 days'
		WHERE object_uri IS NOT NULL`)
	s.locked = session.LockedUploads{From: from.AddDate(0, 0, -2), Until: s.locked.Until.AddDate(0, 0, -2)}
	if got := looked(); !slices.Equal(got, []string{"paid, reused copy"}) { // Admission is later than its copy, and counts.
		t.Fatalf("looked for after the end = %q", got)
	}
}

// Consecutive claims must take consecutive slices even when a pass runs late.
func TestRefreshClaimsStayOnTheTenMinuteGrid(t *testing.T) {
	s := openTestStore(t)
	docs := docstoretest.Open(t)
	if err := s.Refresh(t.Context(), docs.Store); err != nil {
		t.Fatal(err)
	}
	var aligned bool
	if err := s.pool.QueryRow(t.Context(), `SELECT mod(extract(epoch FROM due_at),600)=0
		AND due_at>clock_timestamp() AND due_at<=clock_timestamp()+interval '10 minutes'
		FROM session_privacy_refresh`).Scan(&aligned); err != nil || !aligned {
		t.Fatalf("due_at off the grid: %v %v", aligned, err)
	}
}

func TestRefreshSelectsSettledTranscriptsWithoutAudioOncePerCycle(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('settled');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed)
			VALUES ('settled','s','published',1,2,1,1);
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,settled_at,result)
			SELECT 'settled',key,'s',1,2,'complete',now(),'{}'::jsonb FROM (VALUES ('a'),('b')) AS clips(key)`); err != nil {
		t.Fatal(err)
	}
	total := 0
	for slice := range int64(refreshSlices) {
		var n int
		if err := s.pool.QueryRow(ctx, "SELECT count(*) FROM ("+refreshOwnersSQL+") q WHERE uid='settled'", slice, s.locked.From, s.locked.Until).Scan(&n); err != nil {
			t.Fatal(err)
		}
		total += n
	}
	if total != 1 {
		t.Fatalf("settled owner reads per cycle = %d, want 1", total)
	}
}
