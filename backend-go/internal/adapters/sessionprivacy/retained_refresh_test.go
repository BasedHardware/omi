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
		INSERT INTO queue_tenants(uid) VALUES ('sync-off'),('e2ee'),('failed'),('erased'),('allowed'),('expired'),('resent');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed)
			SELECT uid,'s','conv',1,2,1,1 FROM queue_tenants;
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,settled_at,object_uri,object_generation,received_at)
			SELECT uid,'chunk','s',1,2,
				CASE uid WHEN 'failed' THEN 'failed' ELSE 'complete' END,now(),'gs://fixture/'||uid,
				CASE uid WHEN 'resent' THEN (extract(epoch FROM now())*1000000)::bigint ELSE 7 END,
				CASE WHEN uid IN ('expired','resent') THEN now()-interval '23 days' WHEN uid='sync-off' THEN now()-interval '20 days' ELSE now() END FROM queue_tenants`); err != nil {
		t.Fatal(err)
	}
	for uid, refused := range map[string]bool{"sync-off": true, "e2ee": true, "failed": true, "resent": true, "erased": false, "allowed": false} {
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
		if err := s.pool.QueryRow(ctx, "SELECT COALESCE(array_agg(uid),'{}') FROM ("+refreshOwnersSQL+") q", slice).Scan(&owners); err != nil {
			t.Fatal(err)
		}
		for _, uid := range owners {
			selected[uid]++
		}
	}
	// Audio past the bucket's age rule costs no read. A new copy of an old upload is not past it.
	if !maps.Equal(selected, map[string]int{"sync-off": 1, "e2ee": 1, "failed": 1, "resent": 1, "erased": 1, "allowed": 1}) {
		t.Fatalf("reads in one cycle = %v", selected)
	}
	staged := map[string]bool{"sync-off": true, "e2ee": true, "failed": true, "resent": true, "erased": true, "allowed": true}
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
		if err := s.pool.QueryRow(ctx, "SELECT count(*) FROM ("+refreshOwnersSQL+") q WHERE uid<>'allowed'", slice).Scan(&n); err != nil {
			t.Fatal(err)
		}
		again += n
	}
	if again != 0 {
		t.Fatalf("refused owners with nothing left to purge were read %d times", again)
	}
}

// Hidden words can be older than any sound that the bucket keeps.
func TestRefreshFindsLostRefusalForHiddenWords(t *testing.T) {
	s := openTestStore(t)
	docs := docstoretest.Open(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('sync-off'),('e2ee'),('allowed');
		INSERT INTO hidden_speech(uid,chunk_key,session_id,conversations,capture_start_s,capture_end_s,received_at,route,
				object_uri,object_generation,metadata,result,hidden_at,hidden_until,hidden_by,sure,sound_due_at)
			SELECT uid,key,'s','{}',1,2,now()-interval '25 days','gpu','gs://fixture/'||uid,7,'{}','{}',now()-interval '25 days',
				now()+interval '5 days','{}',key='sure',now()+interval '1 day'
			FROM queue_tenants, unnest(ARRAY['sure','perhaps']) key`); err != nil {
		t.Fatal(err)
	}
	for uid, fields := range map[string]map[string]any{
		"sync-off": {"go_user_refused": true, "go_sync_off": true}, "e2ee": {"go_user_refused": true}, "allowed": {"go_user_refused": false},
	} {
		key := fmt.Sprintf("%x", sha256.Sum256([]byte(uid)))
		fields["go_revision"], fields["go_owner_key"] = time.Unix(1234, 0), key
		if _, err := docs.Raw.Collection(privacyCollection).Doc(key).Set(ctx, fields); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := docs.Raw.Collection("users").Doc("sync-off").Set(ctx, map[string]any{"data_protection_level": "enhanced"}); err != nil {
		t.Fatal(err)
	}
	if _, err := docs.Raw.Collection("users").Doc("e2ee").Set(ctx, map[string]any{"data_protection_level": "e2ee"}); err != nil {
		t.Fatal(err)
	}
	for slice := range int64(refreshSlices) {
		if err := s.refreshSlice(ctx, docs.Store, slice); err != nil {
			t.Fatal(err)
		}
	}
	e := noHold(func(context.Context, string, string) error { return nil })
	e.EndToEnd = func(_ context.Context, uid string) (bool, error) { return uid == "e2ee", nil }
	for range 8 {
		if _, err := s.Purge(ctx, e); err != nil {
			t.Fatal(err)
		}
	}
	var left []string
	if err := s.pool.QueryRow(ctx, `SELECT array_agg(uid||' '||chunk_key||CASE WHEN object_uri IS NULL THEN ', no sound' ELSE '' END ORDER BY uid,chunk_key)
		FROM hidden_speech`).Scan(&left); err != nil {
		t.Fatal(err)
	}
	if want := []string{"allowed perhaps", "allowed sure", "sync-off perhaps, no sound"}; !slices.Equal(left, want) {
		t.Fatalf("left = %q, want %q", left, want)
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
