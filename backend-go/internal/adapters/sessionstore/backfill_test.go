package sessionstore

import (
	"crypto/sha256"
	"errors"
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
