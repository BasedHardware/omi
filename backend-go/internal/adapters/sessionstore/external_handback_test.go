package sessionstore

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func (f externalFixture) start(t *testing.T) {
	t.Helper()
	if epoch, err := f.Enroll(t.Context(), externalUID, f.upload); err != nil || epoch != 1 {
		t.Fatalf("start = %d %v", epoch, err)
	}
	if _, err := f.Sessions.pool.Exec(t.Context(), "INSERT INTO queue_tenants(uid) VALUES ($1)", string(externalUID)); err != nil {
		t.Fatal(err)
	}
}

func (f externalFixture) advance(t *testing.T, done bool, want error) {
	t.Helper()
	got, err := f.Handback(t.Context(), externalUID, 1)
	if got != done || !errors.Is(err, want) {
		t.Fatalf("handback = %t %v, want %t %v", got, err, done, want)
	}
}

func (f externalFixture) receipts(t *testing.T, n int) {
	t.Helper()
	_, err := f.Sessions.pool.Exec(t.Context(), `INSERT INTO session_external_receipts(uid,content_id,epoch,handle,keys,committed,cancelled)
		SELECT $1,lpad(to_hex(i),64,'0'),1,'bp_go_'||lpad(to_hex(i),64,'0'),ARRAY['part'],i>0,i=1
		FROM generate_series(0,$2::int) AS i`, string(externalUID), n)
	if err != nil {
		t.Fatal(err)
	}
}

func TestExternalHandbackDrainsAndResumesAfterRestart(t *testing.T) {
	f := newExternalFixture(t)
	f.start(t)
	f.receipts(t, 101)
	for _, value := range []any{100, 0.01, nil, "0", false, -1} {
		f.ramp(t, value)
		f.advance(t, false, queue.ErrState)
	}
	if f.get(t, f.owner)["batch_engine"] != "to_go" {
		t.Fatal("unobserved rollback transferred custody")
	}
	f.ramp(t, 0)
	if _, err := f.Sessions.pool.Exec(t.Context(), `INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed)
		VALUES ($1,'sid','cid',1,2,1,1)`, string(externalUID)); err != nil {
		t.Fatal(err)
	}
	f.advance(t, false, nil)
	if f.get(t, f.owner)["batch_engine"] != "to_python" || f.db.Exists(t, f.ledger+fmt.Sprintf("%064x", 1)) {
		t.Fatal("published before drain")
	}
	if _, err := f.Sessions.pool.Exec(t.Context(), "UPDATE sessions SET summary_at=clock_timestamp() WHERE uid=$1", string(externalUID)); err != nil {
		t.Fatal(err)
	}
	f.advance(t, false, nil)
	if f.get(t, f.owner)[cursorField] != fmt.Sprintf("%064x", 100) || f.db.Exists(t, f.ledger+fmt.Sprintf("%064x", 101)) {
		t.Fatal("handback was not bounded to one page")
	}
	// A new process needs only the persisted cursor. A subsequent ramp
	// change cannot abandon an epoch that has already been sealed.
	f.Sessions = New(f.Sessions.pool, f.Sessions.queue)
	f.ramp(t, 100)
	f.advance(t, false, nil)
	if _, err := f.Enroll(t.Context(), externalUID, f.upload); !errors.Is(err, queue.ErrState) {
		t.Fatalf("enrolled while parked: %v", err)
	}
	f.advance(t, true, nil)
	f.advance(t, true, nil)
	f.checkRestored(t)
	if epoch, err := f.Enroll(t.Context(), externalUID, f.upload); err != nil || epoch != 3 {
		t.Fatalf("reenroll = %d %v", epoch, err)
	}
	f.advance(t, false, queue.ErrState)
}

func (f externalFixture) checkRestored(t *testing.T) {
	t.Helper()
	owner := f.get(t, f.owner)
	if owner["batch_engine"] != "python" || owner["batch_engine_epoch"] != int64(2) || owner[externalFlag] != nil || owner[cursorField] != nil {
		t.Fatalf("owner not restored: %v", owner)
	}
	if f.db.Exists(t, f.ledger+strings.Repeat("0", 64)) {
		t.Fatal("partial upload acquired a receipt")
	}
	for i, status := range map[int]string{1: "owner_cancelled", 101: "go_session_receipt"} {
		id := fmt.Sprintf("%064x", i)
		r := f.get(t, f.ledger+id)
		if r["job_id"] != "bp_go_"+id || r["status"] != status || r["engine_epoch"] != int64(1) ||
			r["expires_at"] != f.Clock.Now().Add(45*24*time.Hour) {
			t.Fatalf("receipt = %v", r)
		}
	}
}

func TestExternalHandbackConflictIsAtomic(t *testing.T) {
	f := newExternalFixture(t)
	f.start(t)
	f.receipts(t, 2)
	f.ramp(t, 0)
	id := fmt.Sprintf("%064x", 2)
	for field, wrong := range (externalRow{"engine": "python", "engine_epoch": 2, "job_id": "other", "status": "owner_cancelled"}) {
		v := externalRow{"engine": "go", "engine_epoch": 1, "job_id": "bp_go_" + id, "status": "go_session_receipt"}
		v[field] = wrong
		f.put(t, f.ledger+id, v)
		f.advance(t, false, ErrReceiptConflict)
		if f.db.Exists(t, f.ledger+fmt.Sprintf("%064x", 1)) || f.get(t, f.owner)[cursorField] != nil {
			t.Fatalf("partial page or skipped %s conflict", field)
		}
	}
	f.db.Mark(t, string(externalUID), externalRow{"wipe_status": "pending"})
	f.advance(t, false, docstore.ErrOwnerDeleting)
}

func TestExternalHandbackRechecksPageAuthority(t *testing.T) {
	f := newExternalFixture(t)
	f.start(t)
	f.ramp(t, 0)
	hash := strings.TrimPrefix(f.owner, "batch_pipeline_prod_owners/")
	var page externalPage
	if err := f.Docs.Fenced(t.Context(), externalUID, string(externalUID), func(tx *docstore.Tx) error {
		var err error
		page, err = parkExternal(tx, string(externalUID), hash, 1)
		return err
	}); err != nil {
		t.Fatal(err)
	}
	commit := func() error {
		return f.Docs.Fenced(t.Context(), externalUID, string(externalUID), func(tx *docstore.Tx) error {
			return page.commit(tx, string(externalUID), hash, nil, f.Clock.Now())
		})
	}
	f.put(t, f.privacy, externalRow{"go_batch_custody": true, "generation": 1})
	if err := commit(); !errors.Is(err, queue.ErrState) {
		t.Fatalf("generation changed: %v", err)
	}
	f.put(t, f.privacy, externalRow{"go_batch_custody": true})
	owner := f.get(t, f.owner)
	owner[cursorField] = strings.Repeat("b", 64)
	f.put(t, f.owner, owner)
	if err := commit(); !errors.Is(err, queue.ErrState) {
		t.Fatalf("stale cursor: %v", err)
	}
	owner[cursorField] = "not-a-digest"
	f.put(t, f.owner, owner)
	f.advance(t, false, ErrReceiptConflict)
}

// These are no-regression ceilings for review. Dense replay and empty
// handback still exceed the respective routing limits of 121 and 5 reads.
func TestExternalHandbackReadBudget(t *testing.T) {
	for _, tc := range []struct{ total, present, reads, writes int }{
		{0, 0, 13, 2}, {101, 0, 34, 105}, {101, 1, 34, 104}, {101, 101, 130, 4},
	} {
		t.Run(fmt.Sprintf("%d-present-%d", tc.total, tc.present), func(t *testing.T) {
			var reads, writes atomic.Int64
			db := docstoretest.OpenAccounted(t, docstore.Accounting{
				Enabled: func(context.Context) bool { return true },
				Read:    func(_, _, _ string, n int) { reads.Add(int64(n)) },
				Write:   func(_, _, _ string) { writes.Add(1) },
			})
			f := externalFixtureWithDB(t, db)
			f.start(t)
			f.receipts(t, tc.total)
			f.ramp(t, 0)
			// Seed the whole initial set before the first page. Existing receipts
			// have a distinct expiry so a rewrite cannot pass as a replay.
			expiry := f.Clock.Now().Add(time.Hour)
			for i := 1; i <= tc.present; i++ {
				id := fmt.Sprintf("%064x", i)
				status := "go_session_receipt"
				if i == 1 {
					status = "owner_cancelled"
				}
				f.put(t, f.ledger+id, externalRow{"engine": "go", "engine_epoch": 1, "job_id": "bp_go_" + id,
					"status": status, "expires_at": expiry})
			}
			reads.Store(0)
			writes.Store(0)
			if tc.total != 0 {
				for _, last := range []int{100, 101} {
					f.advance(t, false, nil)
					owner := f.get(t, f.owner)
					if owner["batch_engine"] != "to_python" || owner[cursorField] != fmt.Sprintf("%064x", last) {
						t.Fatalf("unexpected cursor or early reopen at %d", last)
					}
					f.Sessions = New(f.Sessions.pool, f.Sessions.queue)
				}
			}
			f.advance(t, true, nil)
			for range 2 {
				f.advance(t, true, nil)
			}
			owner := f.get(t, f.owner)
			if owner["batch_engine"] != "python" || owner["batch_engine_epoch"] != int64(2) || owner[externalFlag] != nil || owner[cursorField] != nil {
				t.Fatal("owner did not stay reopened through both retries")
			}
			t.Logf("transfer reads=%d writes=%d", reads.Load(), writes.Load())
			if reads.Load() > int64(tc.reads) || writes.Load() != int64(tc.writes) {
				t.Fatalf("expected at most %d reads and exactly %d writes", tc.reads, tc.writes)
			}
			rows, err := db.Raw.Collection(strings.TrimSuffix(f.ledger, "/")).Documents(t.Context()).GetAll()
			if err != nil || len(rows) != tc.total {
				t.Fatalf("got %d receipts, want %d: %v", len(rows), tc.total, err)
			}
			for i, row := range rows {
				id := fmt.Sprintf("%064x", i+1)
				status := "go_session_receipt"
				if i == 0 {
					status = "owner_cancelled"
				}
				want := f.Clock.Now().Add(45 * 24 * time.Hour)
				if i < tc.present {
					want = expiry
				}
				v := row.Data()
				if row.Ref.ID != id || v["engine"] != "go" || v["engine_epoch"] != int64(1) ||
					v["job_id"] != "bp_go_"+id || v["status"] != status || v["expires_at"] != want {
					t.Fatalf("incorrect identity, cancellation or lifetime at receipt %d", i+1)
				}
			}
		})
	}
}

func TestExternalHandbackConcurrentInsertIsAtomic(t *testing.T) {
	f := newExternalFixture(t)
	f.start(t)
	f.receipts(t, 2)
	f.ramp(t, 0)
	ctx, cancel := context.WithTimeout(t.Context(), 15*time.Second)
	defer cancel()
	uid := string(externalUID)
	hash := strings.TrimPrefix(f.owner, "batch_pipeline_prod_owners/")
	var page externalPage
	if err := f.Docs.Fenced(ctx, externalUID, uid, func(tx *docstore.Tx) error {
		var err error
		page, err = parkExternal(tx, uid, hash, 1)
		return err
	}); err != nil {
		t.Fatal(err)
	}
	if drained, err := f.Sessions.SealEpoch(ctx, uid, 1); err != nil || !drained {
		t.Fatalf("seal: %v %v", drained, err)
	}
	rows, err := f.Sessions.SealedReceipts(ctx, uid, 1, "")
	if err != nil || len(rows) != 2 {
		t.Fatalf("receipts: %v", err)
	}
	// Let both transactions stage a create before either commits. The emulator
	// may serialize in either order, but only one can acquire this receipt.
	target, err := docstore.Doc("users", uid, "sync_content_ledger", rows[1].ContentID)
	if err != nil {
		t.Fatal(err)
	}
	staged, ready := make(chan struct{}), make(chan struct{})
	wait := func(own, peer chan struct{}) error {
		select {
		case <-own: // Firestore retried the transaction.
		default:
			close(own)
		}
		select {
		case <-peer:
			return nil
		case <-ctx.Done():
			return ctx.Err()
		}
	}
	rival := make(chan error, 1)
	go func() {
		rival <- f.Docs.Fenced(ctx, externalUID, uid, func(tx *docstore.Tx) error {
			if e := tx.Create(target, externalRow{"engine": "go", "engine_epoch": 1,
				"job_id": "other", "status": "go_session_receipt"}); e != nil {
				return e
			}
			return wait(ready, staged)
		})
	}()
	err = f.Docs.Fenced(ctx, externalUID, uid, func(tx *docstore.Tx) error {
		if e := page.commit(tx, uid, hash, rows, f.Clock.Now()); e != nil {
			return e
		}
		return wait(staged, ready)
	})
	other := <-rival
	if (err == nil) == (other == nil) || ctx.Err() != nil {
		t.Fatalf("expected one winner: handback=%v rival=%v", err, other)
	}
	got := f.get(t, f.ledger+rows[1].ContentID)["job_id"]
	first := f.db.Exists(t, f.ledger+rows[0].ContentID)
	cursor := f.get(t, f.owner)[cursorField]
	if err == nil {
		if got != rows[1].Handle || !first || cursor != rows[1].ContentID {
			t.Fatal("winning page was not committed atomically")
		}
		f.advance(t, true, nil)
	} else {
		if got != "other" || first || cursor != nil {
			t.Fatal("concurrent receipt overwritten or partial page committed")
		}
		f.advance(t, false, ErrReceiptConflict)
	}
}

func TestExternalHandbackOperatorLease(t *testing.T) {
	f := newExternalFixture(t)
	f.start(t)
	f.ramp(t, 0)
	f.receipts(t, 101)
	f.advance(t, false, nil)
	hash := strings.TrimPrefix(f.owner, "batch_pipeline_prod_owners/")
	owner := f.get(t, f.owner)
	cursor := fmt.Sprintf("%064x", 100)
	lease := externalRow{"token": "operator", "epoch": int64(1), "until": f.Clock.Now().Add(time.Hour)}
	owner[handbackLease] = lease
	f.put(t, f.owner, owner)
	f.advance(t, false, queue.ErrState)
	// Even a stale worker with a matching cursor cannot advance or finish.
	page := externalPage{epoch: 1, after: cursor}
	id := fmt.Sprintf("%064x", 101)
	for _, receipts := range [][]ExternalReceipt{nil, {{ContentID: id, Handle: "bp_go_" + id}}} {
		err := f.Docs.Fenced(t.Context(), externalUID, string(externalUID), func(tx *docstore.Tx) error {
			return page.commit(tx, string(externalUID), hash, receipts, f.Clock.Now())
		})
		if !errors.Is(err, queue.ErrState) {
			t.Fatalf("operator page advanced: %v", err)
		}
	}
	if f.get(t, f.owner)[cursorField] != cursor || f.db.Exists(t, f.ledger+id) {
		t.Fatal("lease did not fence receipts")
	}
	for _, bad := range []any{nil, externalRow{}, externalRow{"token": "x", "epoch": int64(2), "until": f.Clock.Now().Add(-time.Hour)}} {
		owner[handbackLease] = bad
		f.put(t, f.owner, owner)
		f.advance(t, false, queue.ErrState)
	}
	lease["until"] = f.Clock.Now().Add(-time.Hour)
	owner[handbackLease] = lease
	f.put(t, f.owner, owner)
	// The SQL purge changed a receipt behind this cursor. An expiry
	// cannot allow a normal page or a stale empty-page commit to skip it.
	prior := fmt.Sprintf("%064x", 2)
	tag, err := f.Sessions.pool.Exec(t.Context(), "UPDATE session_external_receipts SET cancelled=true WHERE uid=$1 AND content_id=$2", string(externalUID), prior)
	if err != nil || tag.RowsAffected() != 1 {
		t.Fatalf("cancel: %v %v", tag, err)
	}
	f.advance(t, false, queue.ErrState)
	err = f.Docs.Fenced(t.Context(), externalUID, string(externalUID), func(tx *docstore.Tx) error {
		return page.commit(tx, string(externalUID), hash, nil, f.Clock.Now())
	})
	if !errors.Is(err, queue.ErrState) || f.get(t, f.owner)[cursorField] != cursor || f.db.Exists(t, f.ledger+id) ||
		f.get(t, f.ledger+prior)["status"] != "go_session_receipt" {
		t.Fatalf("expired operator cursor released or overwritten: %v", err)
	}
}

func TestExternalHandbackExpiredBeforeFirstPage(t *testing.T) {
	f := newExternalFixture(t)
	f.start(t)
	f.ramp(t, 0)
	f.receipts(t, 101)
	owner := f.get(t, f.owner)
	owner["batch_engine"] = "to_python"
	lease := externalRow{"token": "operator", "epoch": int64(1), "until": f.Clock.Now().Add(time.Hour)}
	owner[handbackLease] = lease
	f.put(t, f.owner, owner)
	f.advance(t, false, queue.ErrState)
	lease["until"] = f.Clock.Now().Add(-time.Hour)
	lease["seal_only"] = true
	f.put(t, f.owner, owner)
	f.advance(t, false, queue.ErrState)
	var sealed bool
	if err := f.Sessions.pool.QueryRow(t.Context(), "SELECT EXISTS (SELECT FROM session_engine_seals WHERE uid=$1)", string(externalUID)).Scan(&sealed); err != nil || sealed {
		t.Fatalf("dedicated operator lease unexpectedly sealed: %v", err)
	}
	delete(lease, "seal_only")
	f.put(t, f.owner, owner)
	f.advance(t, false, nil)
	if _, ok := f.get(t, f.owner)[handbackLease]; ok {
		t.Fatal("expired lease survived the first page")
	}
	f.advance(t, false, nil)
	f.advance(t, true, nil)
	f.checkRestored(t)
}
