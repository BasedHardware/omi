package sessionstore

import (
	"crypto/sha256"
	"errors"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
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
			if row.Found != (i > 0) || row.Projected != (i > 0) {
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

func TestJournalClaimAndGrantRecheckGenerationZero(t *testing.T) {
	s, q := testStore(t)
	b := docstoretest.Open(t)
	ctx := t.Context()
	const uid = "journal"
	now := time.Now()
	token := strings.Repeat("1", 32)
	content := strings.Repeat("a", 64)
	root := b.Raw.Doc("pendant_journal_prod/" + session.OwnerKey(uid))
	if _, err := root.Set(ctx, map[string]any{"generation": 0, "state": "open"}); err != nil {
		t.Fatal(err)
	}
	if _, err := root.Collection("pendant_journal_work").Doc(content).Set(ctx, map[string]any{"id": content, "state": "claimed", "token": token, "until": 123.5}); err != nil {
		t.Fatal(err)
	}
	if _, err := b.Raw.Doc("users/"+uid).Set(ctx, map[string]any{"subscription": map[string]any{"plan": "plus", "current_period_end": now.Add(24 * time.Hour).Unix()}}); err != nil {
		t.Fatal(err)
	}
	s.Plans = &PlanReader{Docs: b.Store, Clock: clock.Fixed{T: now}}
	key := session.Key(uid, 100, sha256.Sum256([]byte("journal")))
	err := q.Tenant(ctx, uid, func(sc *queue.Scope) error {
		a := sc.Admitting()
		if err := s.CheckClaim(ctx, a, 0, content, token, 123); err != nil {
			return err
		}
		if !errors.Is(s.CheckClaim(ctx, a, 0, content, token, 124), session.ErrLease) || !errors.Is(s.CheckClaim(ctx, a, 0, content, "wrong", 123), session.ErrLease) {
			t.Error("stale claim accepted")
		}
		c := session.Chunk{UID: uid, Key: key, CaptureStart: 100, CaptureEnd: 101, State: session.Pending, Route: session.GPU, Object: session.ObjectRef{URI: "gs://test/a", Generation: 1}, Metadata: []byte(`{"journal_generation":0}`)}
		row, _, err := s.Admit(ctx, a, c)
		if err != nil {
			return err
		}
		c.Key = session.Key(uid, 101, sha256.Sum256([]byte("ordinary")))
		c.Metadata = nil
		regular, _, err := s.Admit(ctx, a, c)
		if err == nil && regular.SessionID == row.SessionID {
			t.Error("independent revocation domains merged")
		}
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
	leases, err := s.ClaimGPU(ctx, 4, 4, 60, time.Minute, 3)
	if err != nil {
		t.Fatal(err)
	}
	for _, lease := range leases {
		if lease.Chunk.Key != key {
			continue
		}
		err = q.Tenant(ctx, uid, func(sc *queue.Scope) error {
			a := sc.Admitting()
			granted, grantErr := s.Authorize(ctx, a, key, lease.Reservation())
			if grantErr != nil || !granted {
				t.Errorf("grant %t: %v", granted, grantErr)
			}
			if _, setErr := root.Set(ctx, map[string]any{"generation": 1, "state": "open"}); setErr != nil {
				return setErr
			}
			if ok, checkErr := s.RecheckGPU(ctx, a, key, lease.Reservation()); ok || !errors.Is(checkErr, session.ErrDeleted) {
				t.Errorf("stale recheck %t: %v", ok, checkErr)
			}
			return nil
		})
		if err != nil {
			t.Fatal(err)
		}
		return
	}
	t.Fatal("journal not claimed")
}

func TestJournalUsageOnlyChargesInsertingWorkAfterProjection(t *testing.T) {
	s, q := testStore(t)
	ctx := t.Context()
	const uid = "journal-debit"
	b := docstoretest.Open(t)
	now := time.Now()
	if _, err := b.Raw.Doc("users/"+uid).Set(ctx, map[string]any{"subscription": map[string]any{"plan": "plus", "current_period_end": now.Add(24 * time.Hour).Unix()}}); err != nil {
		t.Fatal(err)
	}
	s.Plans = &PlanReader{Docs: b.Store, Clock: clock.Fixed{T: now}}
	key := session.Key(uid, 100, sha256.Sum256([]byte("speech")))
	other := session.Key(uid, 110, sha256.Sum256([]byte("failed")))
	content := strings.Repeat("a", 64)
	d := session.UploadDetails{Files: 1, Lane: "backfill", EngineEpoch: 1, ContentID: content, Keys: []session.IdempotencyKey{key, other}}
	err := q.Tenant(ctx, uid, func(sc *queue.Scope) error {
		a := sc.Admitting()
		c := session.Chunk{UID: uid, Key: key, CaptureStart: 100, CaptureEnd: 110, State: session.Pending, Route: session.GPU, Object: session.ObjectRef{URI: "gs://test/a", Generation: 1}, Metadata: []byte(`{"journal_generation":0}`)}
		failed := c
		failed.Key = other
		if _, _, err := s.AdmitUpload(ctx, a, session.UploadHandle(d.Keys), []session.Chunk{c, failed}, d); err != nil {
			return err
		}
		if pending, err := s.Backfill(ctx, a, content); err != nil || pending.Terminal || pending.JournalSeconds != nil {
			t.Errorf("pending %+v %v", pending, err)
		}
		if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET state=CASE WHEN chunk_key=$2 THEN 'complete' ELSE 'failed' END, speech_seconds=3.25,result='{}' WHERE uid=$1`, uid, key); err != nil {
			return err
		}
		if pending, err := s.Backfill(ctx, a, content); err != nil || pending.Terminal || pending.JournalSeconds != nil {
			t.Errorf("unpublished %+v %v", pending, err)
		}
		if _, err := s.pool.Exec(ctx, `UPDATE sessions SET conversation_id='published' WHERE uid=$1`, uid); err != nil {
			return err
		}
		d.ContentID = strings.Repeat("b", 64)
		d.Keys = d.Keys[:1]
		if _, _, err := s.AdmitUpload(ctx, a, session.UploadHandle(d.Keys), []session.Chunk{c}, d); err != nil {
			return err
		}
		for id, want := range map[string]float64{content: 3.25, d.ContentID: 0} {
			row, err := s.Backfill(ctx, a, id)
			if err != nil || !row.Terminal || row.JournalSeconds == nil || *row.JournalSeconds != want || row.Seconds != 0 {
				t.Errorf("settled %+v %v", row, err)
			}
		}
		if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET metadata=jsonb_build_object('hold_content',$2::text) WHERE uid=$1`, uid, content); err != nil {
			return err
		}
		mixed, err := s.Backfill(ctx, a, content)
		if err != nil || !mixed.Terminal || mixed.Projected || mixed.Failed || mixed.Seconds != 3.25 {
			t.Errorf("mixed hold %+v %v", mixed, err)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

func TestBackfillPurgedReceiptWaitsForSurvivors(t *testing.T) {
	s, q := testStore(t)
	ctx := t.Context()
	const uid = "purged"
	err := q.Tenant(ctx, uid, func(sc *queue.Scope) error {
		if _, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) VALUES ('purged');
 INSERT INTO session_external_receipts(uid,content_id,epoch,handle,committed,keys,cancelled,purged_count,purged_journal_seconds)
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
		if row := read(); row.PurgeTerminal || row.JournalSeconds != nil || row.Released {
			t.Fatalf("missing survivor %+v", row)
		}
		if _, err := s.pool.Exec(ctx, `UPDATE session_external_receipts SET purged_count=2 WHERE uid='purged'`); err != nil {
			return err
		}
		for range 2 {
			row := read()
			if !row.PurgeTerminal || !row.Released || !row.Projected || row.Failed || row.JournalSeconds == nil || *row.JournalSeconds != 3.25 {
				t.Fatalf("projected %+v", row)
			}
		}
		if _, err := s.pool.Exec(ctx, `UPDATE session_external_receipts SET purged_unprojected=true,purged_journal_seconds=0 WHERE uid='purged'`); err != nil {
			return err
		}
		if row := read(); !row.PurgeTerminal || !row.Released || row.Projected || row.Failed || *row.JournalSeconds != 0 {
			t.Fatalf("unprojected %+v", row)
		}
		// A part deleted before conversations were recorded leaves the list incomplete.
		if _, err := s.pool.Exec(ctx, `UPDATE session_external_receipts SET purged_conversations='["one"]' WHERE uid='purged'`); err != nil {
			return err
		}
		if row := read(); !row.Released || row.ReleasedBy != nil {
			t.Fatalf("incomplete deletions %+v", row)
		}
		if _, err := s.pool.Exec(ctx, `UPDATE session_external_receipts SET purged_conversations='["one","one"]' WHERE uid='purged'`); err != nil {
			return err
		}
		if row := read(); !slices.Equal(row.ReleasedBy, []string{"one"}) {
			t.Fatalf("deletions %+v", row)
		}
		// One part is deleted and one survives. The original stays until the survivor has its words.
		if _, err := s.pool.Exec(ctx, `
 UPDATE session_external_receipts SET purged_count=1 WHERE uid='purged';
 INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s) VALUES ('purged','s',1,2);
 INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,settled_at,upload_ids)
 VALUES ('purged','other','s',1,2,'failed',clock_timestamp(),ARRAY['handle'])`); err != nil {
			return err
		}
		if row := read(); !row.PurgeTerminal || row.Released {
			t.Fatalf("failed survivor %+v", row)
		}
		if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET state='pending',settled_at=NULL WHERE uid='purged'`); err != nil {
			return err
		}
		if row := read(); row.PurgeTerminal || row.Released {
			t.Fatalf("waiting survivor %+v", row)
		}
		if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET state='silent',session_id=NULL,settled_at=clock_timestamp() WHERE uid='purged'`); err != nil {
			return err
		}
		if row := read(); !row.PurgeTerminal || !row.Released {
			t.Fatalf("settled survivor %+v", row)
		}
		// The survivor holds speech that recognition could not read. Only the original can still give its words.
		if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET metadata='{"speech_detected_no_text":true}' WHERE uid='purged'`); err != nil {
			return err
		}
		if row := read(); !row.PurgeTerminal || row.Released || row.ReleasedBy != nil {
			t.Fatalf("survivor without words %+v", row)
		}
		if _, err := s.pool.Exec(ctx, `
 UPDATE session_external_receipts SET purged_count=0,purged_unprojected=false,cancelled=false,keys=ARRAY['other'] WHERE uid='purged'`); err != nil {
			return err
		}
		if row := read(); !row.Projected || row.Released {
			t.Fatalf("nothing deleted %+v", row)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}
