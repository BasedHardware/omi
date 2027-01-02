package sessionstore

import (
	_ "embed"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

//go:embed native_record_handback.sql
var handbackSQL string

func TestNativeRecordHandback(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	details := session.UploadDetails{Files: 2, Lane: "fresh", Kind: session.NativeRecord,
		RecordRanges: []session.RecordRange{{Start: 100, End: 400, Revision: 1}}}
	good, bad := recordChunk(101, "good", "recording"), recordChunk(103, "bad", "recording")
	rows, err := admitRecord(t, s, q, details, good, bad)
	if err != nil {
		t.Fatal(err)
	}
	handle := good.Key.UploadID()
	if _, err = s.pool.Exec(ctx, `UPDATE session_chunks SET state=CASE WHEN chunk_key=$1 THEN 'failed' ELSE 'complete' END WHERE uid=$2`, bad.Key, recordOwner); err != nil {
		t.Fatal(err)
	}
	if err = q.Tenant(ctx, recordOwner, func(sc *queue.Scope) error {
		status, e := s.Status(ctx, sc.Admitting(), handle)
		if e != nil || status.Status != "partial_failure" || status.Failed != 1 || status.Successful != 1 {
			t.Fatalf("mixed status %+v, %v", status, e)
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	check := func(owner, upload string, count int) {
		t.Helper()
		found, e := s.pool.Query(ctx, handbackSQL, owner, upload)
		if e != nil {
			t.Fatal(e)
		}
		defer found.Close()
		n := 0
		for found.Next() {
			var key string
			if e = found.Scan(&key); e != nil || key != string(bad.Key) {
				t.Fatalf("handback %q, %v", key, e)
			}
			n++
		}
		if found.Err() != nil || n != count {
			t.Fatalf("handback count %d, %v", n, found.Err())
		}
	}
	check(recordOwner, handle, 1)
	check(recordOwner, handle, 1)
	check("other", handle, 0)
	check(recordOwner, bad.Key.UploadID(), 0)
	if _, err = s.pool.Exec(ctx, "UPDATE sessions SET deleted_at=now() WHERE uid=$1 AND session_id=$2", recordOwner, rows[1].SessionID); err != nil {
		t.Fatal(err)
	}
	check(recordOwner, handle, 0)
}
