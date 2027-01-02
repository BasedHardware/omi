package main

import (
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"google.golang.org/grpc/codes"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
)

const (
	deletingCard = "users/deleting/conversations/a"
	eligibleCard = "users/eligible/conversations/b"
	importLedger = "recording_maintenance/sca11601-import"
)

// The deleting owner's recording finished first, so the scan reaches it first.
func seedDeletingPage(t *testing.T) docstoretest.Bench {
	t.Helper()
	b := docstoretest.Open(t)
	now := time.Now().UTC()
	for path, f := range map[string]recordingDoc{
		"users/deleting": {"private_cloud_sync_enabled": true},
		"users/eligible": {"private_cloud_sync_enabled": true},
		deletingCard:     {"recording": true, "status": "in_progress", "private_cloud_sync_enabled": true, "started_at": now.Add(-3 * time.Hour), "finished_at": now.Add(-155 * time.Minute)},
		eligibleCard:     {"recording": true, "status": "in_progress", "private_cloud_sync_enabled": true, "started_at": now.Add(-2 * time.Hour), "finished_at": now.Add(-95 * time.Minute)},
	} {
		if _, err := b.Raw.Doc(path).Set(t.Context(), f); err != nil {
			t.Fatal(err)
		}
	}
	b.Mark(t, "deleting", map[string]any{"wipe_status": "pending"})
	return b
}

func scanImport(t *testing.T, docs *docstore.Store, args ...string) (string, error) {
	t.Helper()
	opt, err := recordingFlags(args)
	if err != nil {
		t.Fatal(err)
	}
	var out strings.Builder
	err = scanRecordings(t.Context(), docs, nil, opt, &out)
	return strings.TrimSpace(out.String()), err
}

func sealEngine(t *testing.T, b docstoretest.Bench, path string) any {
	t.Helper()
	snap, err := b.Raw.Doc(path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return snap.Data()["record_seal_engine"]
}

func TestRecordingImportSkipsDeletingOwner(t *testing.T) {
	b := seedDeletingPage(t)
	before, err := b.Raw.Doc(deletingCard).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	out, err := scanImport(t, b.Store)
	if want := `{"eligible":1,"reserved_cents":2500,"scanned":2,"skipped_deleting":1}`; err != nil || out != want {
		t.Fatalf("preview output=%s error=%v", out, err)
	}
	if b.Exists(t, importLedger) || sealEngine(t, b, eligibleCard) != nil {
		t.Fatal("preview wrote")
	}
	out, err = scanImport(t, b.Store, "--apply")
	if want := `{"committed":1,"eligible":1,"scanned":2,"skipped_deleting":1}`; err != nil || out != want {
		t.Fatalf("apply output=%s error=%v", out, err)
	}
	if sealEngine(t, b, eligibleCard) != "go" || !b.Exists(t, "users/eligible/recording_facts/import-"+digestRecording("b")) {
		t.Fatal("eligible recording was not imported")
	}
	after, err := b.Raw.Doc(deletingCard).Get(t.Context())
	if err != nil || !after.UpdateTime.Equal(before.UpdateTime) || b.Exists(t, "users/deleting/recording_facts/import-"+digestRecording("a")) {
		t.Fatalf("wrote for the deleting owner: %v", err)
	}
	ledger, err := b.Raw.Doc(importLedger).Get(t.Context())
	if err != nil || ledger.Data()["reserved_cents"] != int64(2500) {
		t.Fatalf("budget includes the deleting owner: %v", err)
	}
}

// A marker that cannot be read is not a deleting owner: the run stops and prints no counts.
func TestRecordingImportStopsOnUnreadMarker(t *testing.T) {
	for _, args := range [][]string{nil, {"--apply"}} {
		t.Run(strings.Join(append([]string{"import"}, args...), " "), func(t *testing.T) {
			b := seedDeletingPage(t)
			docs := b.Refusing(t, codes.PermissionDenied, docstore.MarkerCollection+"/deleting")
			out, err := scanImport(t, docs, args...)
			if err == nil || !strings.Contains(err.Error(), "stopped before completing page") || out != "" {
				t.Fatalf("output=%q error=%v", out, err)
			}
			if b.Exists(t, importLedger) || sealEngine(t, b, eligibleCard) != nil {
				t.Fatal("continued past an unread marker")
			}
		})
	}
}

func TestRepair10783SkipsDeletingOwner(t *testing.T) {
	b := seedDeletingPage(t)
	ctx := t.Context()
	conn, err := pgx.Connect(ctx, pgtest.New(t))
	if err != nil {
		t.Fatal(err)
	}
	defer closeConn(ctx, conn)
	if _, err = conn.Exec(ctx, `CREATE TABLE sessions(uid text,conversation_id text,session_id text,revision bigint,flushed bigint,dirty_since timestamptz,deleted_at timestamptz);
 CREATE TABLE session_chunks(uid text,session_id text,state text);
 INSERT INTO sessions VALUES('deleting','a','s',1,1,NULL,NULL);
 INSERT INTO session_chunks VALUES('deleting','s','complete')`); err != nil {
		t.Fatal(err)
	}
	// The second job has no settled session, so it is scanned and found ineligible.
	for id, uid := range map[string]string{"1": "deleting", "2": "eligible"} {
		job := recordingDoc{"uid": uid, "conversation_id": "a", "status": "dead_letter", "last_failure_code": "processing_failed"}
		if _, err = b.Raw.Doc("conversation_finalization_jobs/"+id).Set(ctx, job); err != nil {
			t.Fatal(err)
		}
	}
	for _, apply := range []bool{false, true} {
		var out strings.Builder
		err = scanRecordings(ctx, b.Store, conn, recordingOptions{apply: apply, days: 14}, &out)
		if got := strings.TrimSpace(out.String()); err != nil || got != `{"scanned":2,"skipped_deleting":1}` {
			t.Fatalf("apply=%v output=%s error=%v", apply, got, err)
		}
	}
}
