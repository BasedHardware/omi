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

func TestRepairApproval(t *testing.T) {
	now := time.Date(2026, 12, 29, 12, 0, 0, 0, time.UTC)
	const valid = `{"scope":"repair-10783","environment":"prod","expires_at":"2026-12-29T13:00:00Z","chief_of_staff_ref":"decision-1","go_lead_ref":"decision-2"}`
	key := strings.Repeat("x", 32)
	for _, tc := range []struct {
		name, raw string
		want      bool
	}{
		{"valid", valid, true},
		{"unsigned", valid, false},
		{"static", "chief-of-staff-and-go-lead", false},
		{"expired", strings.Replace(valid, "13:00", "11:00", 1), false},
		{"wrong scope", strings.Replace(valid, "10783", "10784", 1), false},
		{"wrong environment", strings.Replace(valid, "prod", "dev", 1), false},
		{"missing lead", strings.Replace(valid, "decision-2", " ", 1), false},
		{"missing chief", strings.Replace(valid, "decision-1", "", 1), false},
		{"tampered", valid, false},
		{"missing key", valid, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			mac := hmac.New(sha256.New, []byte(key))
			mac.Write([]byte(tc.raw))
			env := map[string]string{"SCA_10783_APPROVAL_KEY": key, "SCA_10783_APPROVAL_JSON": tc.raw, "SCA_10783_APPROVAL_HMAC": hex.EncodeToString(mac.Sum(nil))}
			switch tc.name {
			case "unsigned":
				delete(env, "SCA_10783_APPROVAL_HMAC")
			case "static":
				env = map[string]string{"SCA_10783_APPROVAL": tc.raw}
			case "tampered":
				env["SCA_10783_APPROVAL_JSON"] = strings.Replace(valid, "decision-2", "decision-3", 1)
			case "missing key":
				delete(env, "SCA_10783_APPROVAL_KEY")
			}
			if repairApproved(envLookup(env), now) != tc.want {
				t.Fatal("unexpected approval result")
			}
		})
	}
}

func TestRepairApplyRejectsLegacyApprovalBeforeOpeningStores(t *testing.T) {
	env := map[string]string{
		"OMI_ENV_STAGE": "prod", "FIRESTORE_PROJECT": prodFirestoreProject, "FIRESTORE_DATABASE_ID": "omi-uc1",
		"SCA_10783_APPROVAL": "chief-of-staff-and-go-lead",
	}
	err := recordingMaintenance(t.Context(), []string{"repair-10783", "--apply"}, envLookup(env), io.Discard)
	if err == nil || !strings.Contains(err.Error(), "signed") {
		t.Fatalf("expected receipt refusal, got %v", err)
	}
}

func TestRecordingImportScan(t *testing.T) {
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
