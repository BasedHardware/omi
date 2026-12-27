package sessionstore

import (
	"crypto/sha256"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestBackfillReceiptSurvivesReplayAndSeal(t *testing.T) {
	s, q := testStore(t)
	ctx := t.Context()
	const uid = "held"
	key := session.Key(uid, 100, sha256.Sum256([]byte("first")))
	other := session.Key(uid, 101, sha256.Sum256([]byte("second")))
	content := strings.Repeat("c", 64)
	d := session.UploadDetails{Files: 1, Lane: "backfill", EngineEpoch: 1, ContentID: content, Keys: []session.IdempotencyKey{key, other}}
	handle := session.UploadHandle(d.Keys)
	err := q.Tenant(ctx, uid, func(sc *queue.Scope) error {
		a := sc.Admitting()
		for i, k := range []session.IdempotencyKey{key, other, other} {
			c := session.Chunk{UID: uid, Key: k, CaptureStart: 100, CaptureEnd: 101, State: session.Silent}
			if _, _, err := s.AdmitUpload(ctx, a, handle, []session.Chunk{c}, d); err != nil {
				return err
			}
			row, err := s.Backfill(ctx, a, content)
			if err != nil {
				return err
			}
			if row.RemainingAudioSaved || row.Found != (i > 0) || row.Projected != (i > 0) {
				t.Errorf("step %d: %+v", i, row)
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if drained, err := s.SealEpoch(ctx, uid, 1); err != nil || !drained {
		t.Fatalf("seal %t: %v", drained, err)
	}
	for _, owner := range []string{uid, "other"} {
		if err := q.Tenant(ctx, owner, func(sc *queue.Scope) error {
			row, err := s.Backfill(ctx, sc.Admitting(), content)
			if row.Found != (owner == uid) || row.Found && (row.Handle != handle || row.Segments != 2) {
				t.Errorf("%+v", row)
			}
			return err
		}); err != nil {
			t.Fatal(err)
		}
	}
}

func TestBackfillPurgedReceiptWaitsForSurvivors(t *testing.T) {
	s, q := testStore(t)
	ctx := t.Context()
	const uid = "purged"
	err := q.Tenant(ctx, uid, func(sc *queue.Scope) error {
		if _, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) VALUES ('purged');
 INSERT INTO session_external_receipts(uid,content_id,epoch,handle,committed,keys,cancelled,purged_count,purged_hold_seconds)
 VALUES ('purged',repeat('a',64),1,'handle',true,ARRAY['gone','other'],true,1,3.25);`); err != nil {
			return err
		}
		read := func() BackfillReceipt {
			row, err := s.Backfill(ctx, sc.Admitting(), strings.Repeat("a", 64))
			if err != nil {
				t.Fatal(err)
			}
			return row
		}
		if row := read(); row.PurgeTerminal || row.Terminal {
			t.Fatalf("missing survivor %+v", row)
		}
		if _, err := s.pool.Exec(ctx, `UPDATE session_external_receipts SET purged_count=2 WHERE uid='purged'`); err != nil {
			return err
		}
		for range 2 {
			row := read()
			if row.PurgedCount != 2 || len(row.AudioParts) != 0 || !row.RemainingAudioSaved || !row.PurgeTerminal || !row.Projected || row.Failed || !row.Terminal || row.Seconds != 3.25 {
				t.Fatalf("projected %+v", row)
			}
		}
		if _, err := s.pool.Exec(ctx, `UPDATE session_external_receipts SET purged_unprojected=true,purged_hold_seconds=0 WHERE uid='purged'`); err != nil {
			return err
		}
		if row := read(); !row.PurgeTerminal || row.Projected || row.Failed || row.Seconds != 0 {
			t.Fatalf("unprojected %+v", row)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

func TestBackfillRemainingAudioFollowsManifest(t *testing.T) {
	s, q := testStore(t)
	ctx := t.Context()
	const uid = "owner"
	if _, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) VALUES ('owner');
 INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed)
 VALUES ('owner','sid','cid',1,3,1,1);
 INSERT INTO session_external_receipts(uid,content_id,epoch,handle,committed,keys)
 VALUES ('owner',repeat('a',64),1,'handle',true,ARRAY['one','two']);
 INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,state,result,result_revision,upload_ids,audio_state)
 VALUES ('owner','sid','one',1,2,'complete','{}',1,ARRAY['handle'],'saved'),
        ('owner','sid','two',2,3,'complete','{}',1,ARRAY['handle'],NULL);`); err != nil {
		t.Fatal(err)
	}
	tenantErr := q.Tenant(ctx, uid, func(sc *queue.Scope) error {
		check := func(want bool) {
			t.Helper()
			row, err := s.Backfill(ctx, sc.Admitting(), strings.Repeat("a", 64))
			if err != nil || !row.Projected || row.RemainingAudioSaved != want {
				t.Fatalf("projected=%v saved=%v want=%v err=%v", row.Projected, row.RemainingAudioSaved, want, err)
			}
		}
		// No saver has acknowledged the second piece. Repeated reads cannot advance it.
		check(false)
		check(false)
		for _, state := range append(AudioStates(), "unknown") {
			if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET audio_state=$1 WHERE uid='owner' AND chunk_key='two'`, state); err != nil {
				return err
			}
			check(state == "saved")
		}
		for _, state := range []string{"complete", "silent"} {
			if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET state=$1,
 session_id=CASE WHEN $1='silent' THEN NULL ELSE session_id END,
 result=NULL,result_revision=NULL,audio_state=NULL WHERE uid='owner' AND chunk_key='two'`, state); err != nil {
				return err
			}
			check(false)
		}
		// The projection of the surviving part does not prove audio custody.
		for _, state := range []string{"silent", "no_words", "staged_missing", "conflict", "sync_off", "row_sync_off"} {
			if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET session_id=CASE WHEN $1='silent' THEN NULL ELSE 'sid' END,
            state=CASE WHEN $1='silent' THEN 'silent' ELSE 'complete' END,
            result=CASE WHEN $1='silent' THEN NULL ELSE '{}'::jsonb END,
            result_revision=CASE WHEN $1='silent' THEN NULL ELSE 1 END,
            audio_state=CASE WHEN $1='silent' THEN NULL ELSE $1 END WHERE uid='owner' AND chunk_key='two'`, state); err != nil {
				return err
			}
			row, err := s.Backfill(ctx, sc.Admitting(), strings.Repeat("a", 64))
			if state == "silent" {
				state = "silence"
			}
			if err != nil || row.RemainingAudioSaved || row.AudioParts["two"] != state || row.AudioParts["one"] != "saved" {
				t.Fatalf("outcomes %v: %v", row.AudioParts, err)
			}
		}
		// A user purge can commit before the remaining piece gets its save.
		if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET audio_state=NULL WHERE uid='owner' AND chunk_key='one'`); err != nil {
			return err
		}
		if _, err := s.pool.Exec(ctx, `DELETE FROM session_chunks WHERE uid='owner' AND chunk_key='two'`); err != nil {
			return err
		}
		row, err := s.Backfill(ctx, sc.Admitting(), strings.Repeat("a", 64))
		if err != nil || row.Projected || row.RemainingAudioSaved {
			t.Fatalf("incomplete manifest: %+v %v", row, err)
		}
		if _, err := s.pool.Exec(ctx, `UPDATE session_external_receipts SET purged_count=1,cancelled=true WHERE uid='owner'`); err != nil {
			return err
		}
		check(false)
		if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET audio_state='saved' WHERE uid='owner' AND chunk_key='one'`); err != nil {
			return err
		}
		check(true)
		return nil
	})
	if tenantErr != nil {
		t.Fatal(tenantErr)
	}
}
