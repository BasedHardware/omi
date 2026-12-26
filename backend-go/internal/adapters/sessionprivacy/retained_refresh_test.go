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
)

// Python projects both cloud sync off and E2EE as go_user_refused. Every
// session here is published and its chunks settled, and no notice arrives.
func TestRefreshFindsLostRefusalForRetainedAudio(t *testing.T) {
	s := openTestStore(t)
	docs := docstoretest.Open(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('sync-off'),('sync-failed'),('e2ee'),('failed'),('erased'),('allowed'),('expired'),('resent'),('held-23'),('held-30'),('held-59'),('held-81');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed)
			SELECT uid,'s','conv',1,2,1,1 FROM queue_tenants;
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,settled_at,object_uri,object_generation,received_at)
			SELECT uid,'chunk','s',1,2,
				CASE WHEN uid IN ('failed','sync-failed') OR uid LIKE 'held-%' THEN 'failed' ELSE 'complete' END,now(),'gs://fixture/'||uid,
				CASE uid WHEN 'resent' THEN (extract(epoch FROM now())*1000000)::bigint ELSE 7 END,
				CASE WHEN uid IN ('expired','resent') THEN now()-interval '83 days'
				 WHEN uid LIKE 'held-%' THEN now()-split_part(uid,'-',2)::int*interval '1 day' WHEN uid IN ('sync-off','sync-failed') THEN now()-interval '59 days' ELSE now() END FROM queue_tenants`); err != nil {
		t.Fatal(err)
	}
	for uid, refused := range map[string]bool{"sync-off": true, "sync-failed": true, "e2ee": true, "failed": true, "resent": true,
		"held-23": true, "held-30": true, "held-59": true, "held-81": true, "expired": true, "erased": false, "allowed": false} {
		syncOff := uid == "sync-off" || uid == "sync-failed"
		if syncOff {
			if _, err := docs.Raw.Doc("users/"+uid).Set(ctx, map[string]any{"private_cloud_sync_enabled": false}); err != nil {
				t.Fatal(err)
			}
		}
		key := fmt.Sprintf("%x", sha256.Sum256([]byte(uid)))
		if _, err := docs.Raw.Collection(privacyCollection).Doc(key).Set(ctx, map[string]any{
			"go_revision": time.Unix(1234, 0), "go_owner_key": key, "go_user_refused": refused, "go_sync_off": syncOff, "go_deleting": uid == "erased",
		}); err != nil {
			t.Fatal(err)
		}
	}
	selected := map[string]int{}
	for slice := range int64(refreshSlices) {
		var owners []string
		if err := s.pool.QueryRow(ctx, "SELECT COALESCE(array_agg(uid),'{}') FROM ("+refreshOwnersSQL+") q", slice).Scan(&owners); err != nil {
			t.Fatal(err)
		}
		for _, uid := range owners {
			selected[uid]++
		}
	}
	// Audio past our longest hold costs no read. A new copy of an old upload is not past it.
	if !maps.Equal(selected, map[string]int{"sync-off": 1, "sync-failed": 1, "e2ee": 1, "failed": 1, "resent": 1, "erased": 1, "allowed": 1,
		"held-23": 1, "held-30": 1, "held-59": 1, "held-81": 1}) {
		t.Fatalf("reads in one cycle = %v", selected)
	}
	staged := map[string]bool{"sync-off": true, "sync-failed": true, "e2ee": true, "failed": true, "resent": true, "erased": true, "allowed": true,
		"held-23": true, "held-30": true, "held-59": true, "held-81": true}
	for slice := range int64(refreshSlices) {
		if err := s.refreshSlice(ctx, docs.Store, slice); err != nil {
			t.Fatal(err)
		}
		if err := s.PurgeDue(ctx, noHold(func(_ context.Context, uid, _ string) error {
			delete(staged, uid)
			return nil
		})); err != nil {
			t.Fatal(err)
		}
	}
	// Cloud sync off alone schedules completed audio for erasure, not failed copies.
	if left := slices.Sorted(maps.Keys(staged)); !slices.Equal(left, []string{"allowed", "sync-failed"}) {
		t.Fatalf("audio left after one cycle = %v", left)
	}
	var again int
	for slice := range int64(refreshSlices) {
		var n int
		if err := s.pool.QueryRow(ctx, "SELECT count(*) FROM ("+refreshOwnersSQL+") q WHERE uid NOT IN ('allowed','sync-failed')", slice).Scan(&n); err != nil {
			t.Fatal(err)
		}
		again += n
	}
	if again != 0 {
		t.Fatalf("refused owners with nothing left to purge were read %d times", again)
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
