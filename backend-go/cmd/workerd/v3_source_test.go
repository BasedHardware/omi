package main

import (
	"context"
	"errors"
	"fmt"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestV3SourceRetryAcknowledgesOnlyCommittedNotice(t *testing.T) {
	calls := 0
	h := conversationDelete(func(_ context.Context, uid, conversation string) error {
		calls++
		if uid != "synthetic" || conversation != "source" {
			t.Fatal("owner changed")
		}
		if calls == 1 {
			return errors.New("busy")
		}
		return nil
	})
	for _, want := range []int{503, 204} {
		body := fmt.Sprintf(`{"uid":"synthetic","conversation_id":"source","version":%d}`, batchComputeVersion)
		w := httptest.NewRecorder()
		h.ServeHTTP(w, httptest.NewRequestWithContext(t.Context(), "POST", sessionPrivacyPath+"/v3-source-delete", strings.NewReader(body)))
		if w.Code != want {
			t.Fatalf("got %d, want %d", w.Code, want)
		}
	}
}

func TestV3SourceLateInitializationNoticeIsDeferred(t *testing.T) {
	f, _ := closedUpload(t, true)
	ctx := t.Context()
	p := sessionPurger{queue: f.queue, docs: f.db.Store}
	for _, source := range []bool{false, true} {
		_, setErr := f.db.Raw.Collection("users").Doc(f.uid).Collection("deleted_conversations").Doc("recording").Set(ctx, map[string]any{"v3_source_notice": source})
		if setErr != nil {
			t.Fatal(setErr)
		}
		if source {
			snap, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("deleted_conversations").Doc("recording").Get(ctx)
			if err != nil {
				t.Fatal(err)
			}
			if _, err := p.awaitSource(ctx, f.uid, "recording", snap.CreateTime); err == nil {
				t.Fatal("equal timestamps allowed ordinary cleanup")
			}
		}
		if legacy, err := p.awaitSource(ctx, f.uid, "recording", time.Unix(1, 0)); err != nil || legacy {
			t.Fatalf("touched earlier purge: %v", err)
		}
		pending, err := p.awaitSource(ctx, f.uid, "recording", time.Now().Add(time.Minute))
		if err != nil || pending != source {
			t.Fatalf("source %t pending %t: %v", source, pending, err)
		}
	}
}

// A lost initialize can leave the source ID only in Firestore. Recovery
// must defer the mixed receipt without purging the SQL alias.
func TestV3SourceAfterLostDeviceInitializePreservesNeighbour(t *testing.T) {
	for _, ordinary := range []bool{false, true} {
		for _, witness := range []bool{false, true} {
			for _, saved := range []bool{false, true} {
				name := fmt.Sprintf("ordinary_%t/binding_%t/target_%t", ordinary, witness, saved)
				t.Run(name, func(t *testing.T) {
					f, _ := lostDeviceBinding(t)
					if !witness {
						if _, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("sync_device_bindings").Doc(f.sid).Delete(t.Context()); err != nil {
							t.Fatal(err)
						}
					}
					if !saved {
						if _, err := f.pool.Exec(t.Context(), "UPDATE session_chunks SET metadata=metadata-'device_target' WHERE session_id=$1", f.sid); err != nil {
							t.Fatal(err)
						}
					}
					checkMixedDevice(t, f, ordinary)
				})
			}
		}
	}
}

func checkMixedDevice(t *testing.T, f *recordFixture, ordinary bool) {
	t.Helper()
	ctx := t.Context()
	if _, err := f.pool.Exec(ctx, "INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s) VALUES ($1,'n','neighbour',1,2)", f.uid); err != nil {
		t.Fatal(err)
	}
	if _, err := f.pool.Exec(ctx, `INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,result) VALUES ($1,'other-key','n',1,2,'complete','{"preserve":true}')`, f.uid); err != nil {
		t.Fatal(err)
	}
	if _, err := f.pool.Exec(ctx, `INSERT INTO session_external_receipts(uid,content_id,epoch,handle,keys,committed) SELECT $1,repeat('a',64),3,'shared',ARRAY[chunk_key,'other-key'],true FROM session_chunks WHERE session_id=$2`, f.uid, f.sid); err != nil {
		t.Fatal(err)
	}
	user := f.db.Raw.Collection("users").Doc(f.uid)
	if _, err := user.Collection("deleted_conversations").Doc("recording").Set(ctx, map[string]any{"v3_source_notice": true}); err != nil {
		t.Fatal(err)
	}
	data := f.recording()
	data["deleted"] = true
	if _, err := user.Collection("conversations").Doc("recording").Set(ctx, data); err != nil {
		t.Fatal(err)
	}
	if ordinary {
		if err := f.privacy.EnqueueConversation(ctx, f.uid, "recording"); err != nil {
			t.Fatal(err)
		}
	} else if err := f.privacy.EnqueueV3Source(ctx, f.uid, "recording", time.Now().Add(-time.Minute)); err != nil {
		t.Fatal(err)
	}
	p := sessionPurger{queue: f.queue, docs: f.db.Store}
	f.store.AwaitDeviceSource = p.awaitDeviceSource
	shared := string(session.OriginalKey(strings.Repeat("a", 64), 3))
	lost := false
	erase := sessionprivacy.Eraser{Begin: noHold, AwaitSource: p.awaitSource, Verify: p.verify, Remove: func(_ context.Context, _ string, key string) error {
		if key == shared {
			lost = true
		}
		return nil
	}}
	if _, err := f.privacy.Purge(ctx, erase); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		if err := f.publishExternal(f.runtime.writer); err == nil {
			t.Fatal("mixed device source acknowledged")
		}
	}
	// Force a fresh attempt with and without a previously saved device target.
	if _, err := f.pool.Exec(ctx, "UPDATE sessions SET initialize_started_at=NULL WHERE session_id=$1", f.sid); err != nil {
		t.Fatal(err)
	}
	if err := f.publishExternal(f.runtime.writer); err == nil {
		t.Fatal("fresh initialization acknowledged the deleted source")
	}
	if f.count("SELECT count(*) FROM session_privacy_purges WHERE conversation_id <> 'recording'") != 0 {
		t.Fatal("created an unscoped alias purge")
	}
	for range 2 {
		if _, err := f.privacy.Purge(ctx, erase); err != nil {
			t.Fatal(err)
		}
	}
	var alive, pending, gone bool
	if err := f.pool.QueryRow(ctx, `SELECT EXISTS(SELECT FROM session_chunks WHERE chunk_key='other-key'), (cancelled OR v3_original_pending IS NOT NULL OR purged_count IS NOT NULL), NOT EXISTS(SELECT FROM session_chunks WHERE session_id=$1) FROM session_external_receipts WHERE handle='shared'`, f.sid).Scan(&alive, &pending, &gone); err != nil {
		t.Fatal(err)
	}
	if lost || !alive || pending || gone {
		t.Fatalf("shared original gone=%v, neighbour alive=%v, quarantine=%v, erased chunk gone=%v", lost, alive, pending, gone)
	}
}

// The automated installer migrates only queue and sessionstore. Prove a
// disabled worker can still serve the old privacy schema until migrate-only.
func TestV3SourceDisabledOnPrivacy008(t *testing.T) {
	f, _ := lostDeviceBinding(t)
	ctx := t.Context()
	if _, err := f.pool.Exec(ctx, `ALTER TABLE session_privacy_purges DROP COLUMN v3_source;
        ALTER TABLE session_external_receipts DROP COLUMN v3_original_pending`); err != nil {
		t.Fatal(err)
	}
	if err := checkPrivacySchema(ctx, f.privacy, false); err != nil {
		t.Fatalf("disabled startup: %v", err)
	}
	if err := checkPrivacySchema(ctx, f.privacy, true); err == nil {
		t.Fatal("activation without migration")
	}
	if err := f.privacy.EnqueueV3Source(ctx, f.uid, "recording", time.Now().Add(-time.Minute)); err == nil {
		t.Fatal("accepted a V3 source on old schema")
	}
	user := f.db.Raw.Collection("users").Doc(f.uid)
	if _, err := user.Collection("conversations").Doc("recording").Delete(ctx); err != nil {
		t.Fatal(err)
	}
	if err := f.privacy.EnqueueConversation(ctx, f.uid, "recording"); err != nil {
		t.Fatal(err)
	}
	f.passes(2)
	if err := f.publishExternal(f.runtime.writer); err != nil {
		t.Fatal(err)
	}
	f.passes(2)
	if f.count("SELECT count(*) FROM session_chunks") != 0 || f.count("SELECT count(*) FROM session_privacy_purges WHERE finished_at IS NULL") != 0 {
		t.Fatal("legacy deletion did not finish")
	}
	if err := f.privacy.Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	if err := checkPrivacySchema(ctx, f.privacy, true); err != nil {
		t.Fatalf("after migration: %v", err)
	}
}

// Even an authenticated retry cannot turn old tombstones into cleanups.
func TestV3SourceRequiresNewPairOfTombstones(t *testing.T) {
	f, _ := closedUpload(t, true)
	ctx := t.Context()
	p := sessionPurger{queue: f.queue, docs: f.db.Store, store: f.privacy}
	h := conversationDelete(p.enqueueSource)
	request := func(want int) {
		t.Helper()
		body := fmt.Sprintf(`{"uid":%q,"conversation_id":"recording","version":%d}`, f.uid, batchComputeVersion)
		w := httptest.NewRecorder()
		h.ServeHTTP(w, httptest.NewRequestWithContext(t.Context(), "POST", sessionPrivacyPath+"/v3-source-delete", strings.NewReader(body)))
		if w.Code != want {
			t.Fatalf("source response %d, want %d", w.Code, want)
		}
	}
	tombs := f.db.Raw.Collection("users").Doc(f.uid).Collection("deleted_conversations")
	put := func(id string, m map[string]any) {
		t.Helper()
		if _, err := tombs.Doc(id).Set(ctx, m); err != nil {
			t.Fatal(err)
		}
	}
	request(503)
	put("card", map[string]any{"deleted": true})
	put("new", map[string]any{"v3_source_cascade": true})
	put("recording", map[string]any{"deleted": true})
	request(503)
	put("recording", map[string]any{"v3_source_notice": true, "v3_source_card": "card"})
	request(503)
	if f.count("SELECT count(*) FROM session_privacy_purges") != 0 {
		t.Fatal("adopted historical tombstone")
	}
	put("recording", map[string]any{"v3_source_notice": true, "v3_source_card": "new"})
	request(204)
	request(204)
	if f.count("SELECT count(*) FROM session_privacy_purges WHERE v3_source") != 1 {
		t.Fatal("expected one new closure")
	}
}

func TestV3SourceDoesNotReplaceOldDevicePurge(t *testing.T) {
	f, _ := lostDeviceBinding(t)
	ctx := t.Context()
	if _, err := f.pool.Exec(ctx, `INSERT INTO session_privacy_purges(uid,conversation_id,enqueued_at,retry_at)
	VALUES ($1,$2,now()-interval '1 day',now()+interval '1 day')`, f.uid, f.sid); err != nil {
		t.Fatal(err)
	}
	user := f.db.Raw.Collection("users").Doc(f.uid)
	if _, err := user.Collection("deleted_conversations").Doc("recording").Set(ctx, map[string]any{"v3_source_notice": true}); err != nil {
		t.Fatal(err)
	}
	if err := f.privacy.EnqueueV3Source(ctx, f.uid, "recording", time.Now()); err != nil {
		t.Fatal(err)
	}
	if err := f.publishExternal(f.runtime.writer); err != nil && !errors.Is(err, session.ErrMissingBinding) {
		t.Fatal(err)
	}
	var unchanged bool
	if err := f.pool.QueryRow(ctx, `SELECT (v3_source IS NULL AND retry_at>now() AND fenced_at IS NULL)
	FROM session_privacy_purges WHERE uid=$1 AND conversation_id=$2`, f.uid, f.sid).Scan(&unchanged); err != nil || !unchanged {
		t.Fatalf("old alias modified: %v", err)
	}
}

// A deleted legacy binding still has its old authority without a scoped marker.
func TestV3SourceLegacyBindingWithoutDeviceWitness(t *testing.T) {
	for _, tombstone := range []bool{false, true} {
		t.Run(fmt.Sprintf("tombstone_%t", tombstone), func(t *testing.T) {
			f, _ := lostDeviceBinding(t)
			ctx := t.Context()
			p := sessionPurger{queue: f.queue, docs: f.db.Store}
			f.store.AwaitDeviceSource = p.awaitDeviceSource
			user := f.db.Raw.Collection("users").Doc(f.uid)
			if _, err := user.Collection("sync_device_bindings").Doc(f.sid).Delete(ctx); err != nil {
				t.Fatal(err)
			}
			data := f.recording()
			data["deleted"] = true
			if _, err := user.Collection("conversations").Doc("recording").Set(ctx, data); err != nil {
				t.Fatal(err)
			}
			if tombstone {
				f.writeTombstone("recording")
			}
			if err := f.publishExternal(f.runtime.writer); err != nil {
				t.Fatal(err)
			}
			for range 2 {
				if err := f.purgePass(); err != nil {
					t.Fatal(err)
				}
			}
			if f.count("SELECT count(*) FROM session_chunks") != 0 {
				t.Fatal("unmarked device deletion did not finish")
			}
		})
	}
}

// Ordinary SQL notices remain sufficient for normal device recovery.
func TestV3SourceLegacyDeviceNoticeStillErases(t *testing.T) {
	for _, tombstone := range []bool{false, true} {
		t.Run(fmt.Sprintf("tombstone_%t", tombstone), func(t *testing.T) {
			f, _ := lostDeviceBinding(t)
			ctx := t.Context()
			p := sessionPurger{queue: f.queue, docs: f.db.Store}
			f.store.AwaitDeviceSource = p.awaitDeviceSource
			if _, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc("recording").Delete(ctx); err != nil {
				t.Fatal(err)
			}
			if tombstone {
				f.writeTombstone("recording")
			}
			if err := f.privacy.EnqueueConversation(ctx, f.uid, "recording"); err != nil {
				t.Fatal(err)
			}
			if err := f.publishExternal(f.runtime.writer); err != nil {
				t.Fatal(err)
			}
			for range 4 {
				if _, err := f.privacy.Purge(ctx, sessionprivacy.Eraser{Begin: noHold, AwaitSource: p.awaitSource, Verify: p.verify, Remove: func(context.Context, string, string) error { return nil }}); err != nil {
					t.Fatal(err)
				}
			}
			if f.count("SELECT count(*) FROM session_chunks") != 0 {
				t.Fatal("ordinary deletion did not finish")
			}
		})
	}
}
