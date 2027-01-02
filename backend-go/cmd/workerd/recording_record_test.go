package main

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"google.golang.org/grpc/codes"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
)

const (
	refusedCard  = "users/refused/conversations/a"
	refusedClaim = "users/refused/conversations/card"
	validCard    = "users/valid/conversations/b"
	validClaim   = "users/valid/conversations/card"
)

// guardState is what the recording guard reads for the refused owner.
type guardState struct {
	name     string
	profile  recordingDoc // nil leaves the profile missing
	privacy  recordingDoc
	deleting bool
}

func refusedStates() []guardState {
	return []guardState{
		{name: "missing profile"},
		{name: "migration in progress", profile: recordingDoc{"migration_status": "running"}},
		{name: "privacy blocked", profile: recordingDoc{"private_cloud_sync_enabled": true}, privacy: recordingDoc{"blocked": true}},
		{name: "privacy purging", profile: recordingDoc{"private_cloud_sync_enabled": true}, privacy: recordingDoc{"purging": true}},
	}
}

func malformedPrivacy() guardState {
	return guardState{name: "malformed privacy", profile: recordingDoc{"private_cloud_sync_enabled": true}, privacy: recordingDoc{"generation": "one"}}
}

func maintenanceMode(apply bool) string {
	if apply {
		return "apply"
	}
	return "preview"
}

func importArgs(apply bool) []string {
	if apply {
		return []string{"--apply"}
	}
	return nil
}

func putDocs(t *testing.T, b docstoretest.Bench, docs map[string]recordingDoc) {
	t.Helper()
	for path, f := range docs {
		if _, err := b.Raw.Doc(path).Set(t.Context(), f); err != nil {
			t.Fatal(err)
		}
	}
}

func updateTime(t *testing.T, b docstoretest.Bench, path string) time.Time {
	t.Helper()
	snap, err := b.Raw.Doc(path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return snap.UpdateTime
}

func seedOwners(t *testing.T, b docstoretest.Bench, state guardState) {
	t.Helper()
	docs := map[string]recordingDoc{"users/valid": {"private_cloud_sync_enabled": true}}
	if state.profile != nil {
		docs["users/refused"] = state.profile
	}
	if state.privacy != nil {
		docs["batch_pipeline_privacy/"+digestRecording("refused")] = state.privacy
	}
	putDocs(t, b, docs)
	if state.deleting {
		b.Mark(t, "refused", map[string]any{"wipe_status": "pending"})
	}
}

// The refused owner's recording finished first, so the scan reaches it first.
func seedRefusedPage(t *testing.T, state guardState) docstoretest.Bench {
	t.Helper()
	b := docstoretest.Open(t)
	seedOwners(t, b, state)
	now := time.Now().UTC()
	putDocs(t, b, map[string]recordingDoc{
		refusedCard: {"recording": true, "status": "in_progress", "private_cloud_sync_enabled": true, "started_at": now.Add(-3 * time.Hour), "finished_at": now.Add(-155 * time.Minute)},
		validCard:   {"recording": true, "status": "in_progress", "private_cloud_sync_enabled": true, "started_at": now.Add(-2 * time.Hour), "finished_at": now.Add(-95 * time.Minute)},
	})
	return b
}

// Both owners hold a repairable false failure. The refused owner's job sorts first.
func seedRefusedRepairs(t *testing.T, state guardState) (docstoretest.Bench, *pgx.Conn) {
	t.Helper()
	b := docstoretest.Open(t)
	seedOwners(t, b, state)
	start := time.Now().Add(-120 * time.Hour)
	end := start.Add(time.Minute)
	for _, owner := range []struct{ uid, cid, job string }{{"refused", "a", "1"}, {"valid", "b", "2"}} {
		putDocs(t, b, map[string]recordingDoc{
			"conversation_finalization_jobs/" + owner.job:        {"uid": owner.uid, "conversation_id": owner.cid, "status": "dead_letter", "last_failure_code": "processing_failed", "finalization_revision": 1},
			"users/" + owner.uid + "/conversations/" + owner.cid: {"started_at": start, "finished_at": end, "finalization_status": "dead_letter", "finalization_job_id": owner.job, "finalization_revision": 1, "sync_batch_session_id": "s", "sync_batch_session_revision": 1, "recording": true, "record_lane_owner": "batch_live_v1", "record_audio_closed": true, "private_cloud_sync_enabled": true, "server_batch_only": true, "listen_batch_producer": recordingDoc{"version": 1}, "has_content": true, "status": "completed", "claims": []any{recordingDoc{"conversation_id": "card"}}},
			"users/" + owner.uid + "/conversations/card":         {"started_at": start, "finished_at": end, "v3_recording_ids": []string{owner.cid}, "v3_derived": true, "v3_process_failed": true, "v3_process_failure_reason": "transcription"},
		})
	}
	ctx := t.Context()
	conn, err := pgx.Connect(ctx, pgtest.New(t))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { closeConn(context.WithoutCancel(ctx), conn) })
	if _, err = conn.Exec(ctx, `CREATE TABLE sessions(uid text,conversation_id text,session_id text,revision bigint,flushed bigint,dirty_since timestamptz,deleted_at timestamptz);
 CREATE TABLE session_chunks(uid text,session_id text,state text);
 INSERT INTO sessions VALUES('refused','a','s',1,1,NULL,NULL),('valid','b','s',1,1,NULL,NULL);
 INSERT INTO session_chunks VALUES('refused','s','complete'),('valid','s','complete')`); err != nil {
		t.Fatal(err)
	}
	return b, conn
}

func scanRepairs(ctx context.Context, docs *docstore.Store, conn *pgx.Conn, apply bool) (string, error) {
	var out strings.Builder
	err := scanRecordings(ctx, docs, conn, recordingOptions{apply: apply, days: 14}, &out)
	return strings.TrimSpace(out.String()), err
}

func TestRecordingImportSkipsRefusedRecord(t *testing.T) {
	for _, state := range refusedStates() {
		t.Run(state.name, func(t *testing.T) {
			b := seedRefusedPage(t, state)
			before := updateTime(t, b, refusedCard)
			out, err := scanImport(t, b.Store)
			if want := `{"eligible":1,"reserved_cents":2500,"scanned":2,"skipped_record":1}`; err != nil || out != want {
				t.Fatalf("preview output=%s error=%v", out, err)
			}
			if b.Exists(t, importLedger) || sealEngine(t, b, validCard) != nil {
				t.Fatal("preview wrote")
			}
			out, err = scanImport(t, b.Store, "--apply")
			if want := `{"committed":1,"eligible":1,"scanned":2,"skipped_record":1}`; err != nil || out != want {
				t.Fatalf("apply output=%s error=%v", out, err)
			}
			if sealEngine(t, b, validCard) != "go" || !b.Exists(t, "users/valid/recording_facts/import-"+digestRecording("b")) {
				t.Fatal("valid recording was not imported")
			}
			if !updateTime(t, b, refusedCard).Equal(before) || b.Exists(t, "users/refused/recording_facts/import-"+digestRecording("a")) {
				t.Fatal("wrote for the refused owner")
			}
			ledger, err := b.Raw.Doc(importLedger).Get(t.Context())
			if err != nil || ledger.Data()["reserved_cents"] != int64(2500) {
				t.Fatalf("budget includes the refused owner: %v", err)
			}
		})
	}
}

func TestRepair10783SkipsRefusedRecord(t *testing.T) {
	for _, state := range refusedStates() {
		t.Run(state.name, func(t *testing.T) {
			b, conn := seedRefusedRepairs(t, state)
			source, claim := updateTime(t, b, refusedCard), updateTime(t, b, refusedClaim)
			validBefore := updateTime(t, b, validClaim)
			out, err := scanRepairs(t.Context(), b.Store, conn, false)
			if want := `{"eligible":1,"scanned":2,"skipped_record":1}`; err != nil || out != want {
				t.Fatalf("preview output=%s error=%v", out, err)
			}
			if !updateTime(t, b, validClaim).Equal(validBefore) {
				t.Fatal("preview wrote")
			}
			out, err = scanRepairs(t.Context(), b.Store, conn, true)
			if want := `{"committed":1,"eligible":1,"scanned":2,"skipped_record":1}`; err != nil || out != want {
				t.Fatalf("apply output=%s error=%v", out, err)
			}
			if updateTime(t, b, validClaim).Equal(validBefore) {
				t.Fatal("valid recording was not repaired")
			}
			if !updateTime(t, b, refusedCard).Equal(source) || !updateTime(t, b, refusedClaim).Equal(claim) {
				t.Fatal("wrote for the refused owner")
			}
		})
	}
}

// A deleting owner that the guard would also refuse counts once, as deleting.
func TestMaintenanceCountsDeletingBeforeRecord(t *testing.T) {
	state := guardState{deleting: true}
	for _, apply := range []bool{false, true} {
		t.Run("import "+maintenanceMode(apply), func(t *testing.T) {
			out, err := scanImport(t, seedRefusedPage(t, state).Store, importArgs(apply)...)
			want := `{"eligible":1,"reserved_cents":2500,"scanned":2,"skipped_deleting":1}`
			if apply {
				want = `{"committed":1,"eligible":1,"scanned":2,"skipped_deleting":1}`
			}
			if err != nil || out != want {
				t.Fatalf("output=%s error=%v", out, err)
			}
		})
		t.Run("repair "+maintenanceMode(apply), func(t *testing.T) {
			b, conn := seedRefusedRepairs(t, state)
			out, err := scanRepairs(t.Context(), b.Store, conn, apply)
			want := `{"eligible":1,"scanned":2,"skipped_deleting":1}`
			if apply {
				want = `{"committed":1,"eligible":1,"scanned":2,"skipped_deleting":1}`
			}
			if err != nil || out != want {
				t.Fatalf("output=%s error=%v", out, err)
			}
		})
	}
}

// Malformed metadata and a guard read that fails stop the run, print no counts
// and do not reach the valid recording.
func TestMaintenanceStopsOnUnknownGuardState(t *testing.T) {
	healthy := guardState{profile: recordingDoc{"private_cloud_sync_enabled": true}}
	privacyPath := "batch_pipeline_privacy/" + digestRecording("refused")
	for _, tc := range []struct {
		name   string
		state  guardState
		refuse string
	}{
		{"malformed privacy", malformedPrivacy(), ""},
		{"unread privacy", healthy, privacyPath},
		{"unread lease", healthy, "users/refused/conversation_v3_leases/builder"},
	} {
		for _, apply := range []bool{false, true} {
			open := func(t *testing.T, b docstoretest.Bench) *docstore.Store {
				t.Helper()
				if tc.refuse == "" {
					return b.Store
				}
				return b.Refusing(t, codes.PermissionDenied, tc.refuse)
			}
			t.Run("import "+tc.name+" "+maintenanceMode(apply), func(t *testing.T) {
				b := seedRefusedPage(t, tc.state)
				out, err := scanImport(t, open(t, b), importArgs(apply)...)
				if err == nil || !strings.Contains(err.Error(), "stopped before completing page") || out != "" {
					t.Fatalf("output=%q error=%v", out, err)
				}
				if b.Exists(t, importLedger) || sealEngine(t, b, validCard) != nil {
					t.Fatal("continued past the failure")
				}
			})
			t.Run("repair "+tc.name+" "+maintenanceMode(apply), func(t *testing.T) {
				b, conn := seedRefusedRepairs(t, tc.state)
				before := updateTime(t, b, validClaim)
				out, err := scanRepairs(t.Context(), open(t, b), conn, apply)
				if err == nil || !strings.Contains(err.Error(), "stopped before completing page") || out != "" {
					t.Fatalf("output=%q error=%v", out, err)
				}
				if !updateTime(t, b, validClaim).Equal(before) {
					t.Fatal("continued past the failure")
				}
			})
		}
	}
}

func TestCountCandidateErrors(t *testing.T) {
	for _, tc := range []struct {
		name string
		err  error
		skip string // empty: the scan stops
	}{
		{"deleting", docstore.ErrOwnerDeleting, "skipped_deleting"},
		{"record", pushdrecord.ErrRecord, "skipped_record"},
		{"wrapped record", fmt.Errorf("guard: %w", pushdrecord.ErrRecord), "skipped_record"},
		{"deleting wins over record", errors.Join(pushdrecord.ErrRecord, docstore.ErrOwnerDeleting), "skipped_deleting"},
		{"schema", pushdrecord.ErrSchema, ""},
		{"retained", pushdrecord.ErrRetained, ""},
		{"canceled", context.Canceled, ""},
		{"deadline", context.DeadlineExceeded, ""},
		{"store call", &docstore.CallError{Kind: docstore.KindTransient, Code: codes.Unavailable.String()}, ""},
		{"missing", docstore.ErrMissing, ""},
		{"unexpected", errors.New("unexpected"), ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			totals := map[string]int64{}
			err := countCandidate(totals, true, true, tc.err)
			if tc.skip == "" {
				if err == nil || len(totals) != 0 {
					t.Fatalf("totals=%v error=%v", totals, err)
				}
				return
			}
			if err != nil || len(totals) != 1 || totals[tc.skip] != 1 {
				t.Fatalf("totals=%v error=%v", totals, err)
			}
		})
	}
}
