package sessionstore

import (
	"errors"
	"fmt"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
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
	f.put(t, f.ledger+fmt.Sprintf("%064x", 2), externalRow{"job_id": "other"})
	f.advance(t, false, ErrReceiptConflict)
	if f.db.Exists(t, f.ledger+fmt.Sprintf("%064x", 1)) || f.get(t, f.owner)[cursorField] != nil {
		t.Fatal("partial page or skipped conflict")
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
