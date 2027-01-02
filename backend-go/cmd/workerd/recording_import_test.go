package main

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"io"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestRepairApplyRefusesUnsafeTargetsBeforeOpeningStores(t *testing.T) {
	t.Parallel()
	const local = "postgres://worker@127.0.0.1/test?sslmode=disable"
	const emulator = "127.0.0.1:8080"
	const receipt = `{"scope":"repair-10783","environment":"prod","expires_at":"9999-12-29T13:00:00Z","chief_of_staff_ref":"decision-1","go_lead_ref":"decision-2"}`
	key := strings.Repeat("x", 32)
	mac := hmac.New(sha256.New, []byte(key))
	mac.Write([]byte(receipt))
	approvalHMAC := hex.EncodeToString(mac.Sum(nil)) // Once: Sum changes mac, and the subtests are parallel.
	for _, tc := range []struct {
		name, stage, project, database, host, want string
	}{
		{"production", "prod", prodFirestoreProject, local, emulator, "explicit non-production"},
		{"production stage", "prod", "demo-test", local, emulator, "explicit non-production"},
		{"production project", "dev", prodFirestoreProject, local, emulator, "explicit non-production"},
		{"empty", "", "demo-test", local, emulator, "explicit non-production"},
		{"unknown", "staging", "demo-test", local, emulator, "explicit non-production"},
		{"remote database", "dev", "demo-test", "postgres://worker@prod.example/jobs?sslmode=require", emulator, "local Postgres"},
		{"remote fallback", "test", "demo-test", "postgres://worker@127.0.0.1,prod.example/jobs?sslmode=require", emulator, "local Postgres"},
		{"missing emulator", "local", "demo-test", local, "", "Firestore emulator"},
		{"remote emulator", "dev", "demo-test", local, "remote.example:8080", "cannot open recording store"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			env := map[string]string{
				"OMI_ENV_STAGE": tc.stage, "FIRESTORE_PROJECT": tc.project, "DATABASE_URL": tc.database, "FIRESTORE_EMULATOR_HOST": tc.host,
				"GO_RECORD_SEAL": "true", "GO_RECORDING_SHADOW": "true",
				"SCA_10783_APPROVAL_KEY": key, "SCA_10783_APPROVAL_JSON": receipt, "SCA_10783_APPROVAL_HMAC": approvalHMAC,
			}
			err := recordingMaintenance(t.Context(), []string{"repair-10783", "--apply"}, envLookup(env), io.Discard)
			if err == nil || !strings.Contains(err.Error(), tc.want) {
				t.Fatalf("expected %q, got %v", tc.want, err)
			}
		})
	}
}

func TestRecordingImportScan(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	ctx := t.Context()
	since := time.Now().UTC().Truncate(time.Second)
	scan := recordingImportScan(since)
	scan.Limit = 1
	for id, status := range map[string]string{"a": "in_progress", "b": "completed", "c": "deleted", "d": "in_progress"} {
		end := since.Add(time.Hour)
		if id == "d" {
			end = since.Add(-time.Hour)
		}
		if _, err := b.Raw.Doc("users/u/conversations/"+id).Set(ctx, recordingDoc{"status": status, "started_at": since, "finished_at": end}); err != nil {
			t.Fatal(err)
		}
	}
	for _, id := range []string{"a", "b"} {
		rows, err := b.Store.ScanGroup(ctx, scan)
		if err != nil || len(rows) != 1 || rows[0].Path != "users/u/conversations/"+id {
			t.Fatalf("page %s: %v %v", id, rows, err)
		}
		f := rows[0].Fields
		if !inImportWindow(f, since) {
			t.Fatal("missing import candidate")
		}
		for _, field := range []string{"created_at", "started_at", "finished_at"} {
			old := f[field]
			f[field] = since.Add(-time.Second)
			if inImportWindow(f, since) {
				t.Fatalf("accepted old %s", field)
			}
			f[field] = old
		}
		scan.AfterPath = rows[0].Path
		scan.After = []any{f["finished_at"]}
	}
	if rows, err := b.Store.ScanGroup(ctx, scan); err != nil || len(rows) != 0 {
		t.Fatalf("unexpected candidates %v %v", rows, err)
	}
}
