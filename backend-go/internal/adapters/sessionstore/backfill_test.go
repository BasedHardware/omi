package sessionstore

import (
	"crypto/sha256"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestBackfillReceiptSurvivesReplayAndSeal(t *testing.T) {
	t.Parallel()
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

func TestBackfillPurgedReceiptWaitsForSurvivors(t *testing.T) {
	t.Parallel()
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
			if !row.PurgeTerminal || !row.Projected || row.Failed || !row.Terminal || row.Seconds != 3.25 {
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
