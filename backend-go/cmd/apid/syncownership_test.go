package main

import (
	"crypto/sha256"
	"fmt"
	"strings"
	"sync"
	"testing"
)

// open writes the operator's Go intake control, which a missing document keeps closed.
func (f *uploads) open(t *testing.T, open bool) {
	t.Helper()
	f.put(t, "rollout_cohorts/go-batch-intake", map[string]any{"schema_version": 1, "environment": "prod", "open": open})
}

func (f *uploads) ramp(t *testing.T, percent any) {
	t.Helper()
	f.open(t, true)
	f.put(t, "rollout_cohorts/_ramp", map[string]any{"revision": 1, "schema_version": 1, "envs": map[string]any{
		"prod": map[string]any{"legacy_sync": "dark", "percents": map[string]any{
			"go-batch-bucket-percent": percent, "batch-pipeline": 100, "legacy-sync": 100}}}})
}

func (f *uploads) owner(t *testing.T) map[string]any {
	t.Helper()
	doc, err := f.db.Raw.Doc(fmt.Sprintf("batch_pipeline_prod_owners/%x", sha256.Sum256([]byte(uploadOwner)))).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return doc.Data()
}

func (f *uploads) python(t *testing.T) {
	t.Helper()
	hash := fmt.Sprintf("%x", sha256.Sum256([]byte(uploadOwner)))
	f.put(t, "batch_pipeline_prod_owners/"+hash, map[string]any{"batch_engine": "python", "batch_engine_epoch": 1})
	f.put(t, "batch_pipeline_privacy/"+hash, map[string]any{"generation": 1})
}

func TestSyncUploadEnrollConcurrent(t *testing.T) {
	f := openUpload(t)
	f.python(t)
	item := recordedUploads(t)[0]
	var group sync.WaitGroup
	for range 3 {
		group.Go(func() {
			r := f.post(t, item, "")
			if r.Code != 202 || !strings.Contains(r.Body.String(), fmt.Sprint(item.Start["job_id"])) {
				t.Errorf("retry %d %s", r.Code, r.Body)
			}
		})
	}
	group.Wait()
	f.counts(t, 1, len(item.Digests))
	if p := f.owner(t); p["batch_engine"] != "to_go" || p["go_batch_external"] != true || p["batch_engine_epoch"] != int64(2) {
		t.Fatalf("incorrect claim: %v", p)
	}
	if f.objects.attempts != len(f.objects.staged) {
		t.Fatal("retry staged another generation")
	}
}

func TestSyncUploadEnrollFences(t *testing.T) {
	item := recordedUploads(t)[0]
	for _, name := range []string{"unready", "protected", "batch", "writer", "record", "repair", "byok", "privacy", "prior", "deleted", "outside", "malformed", "disabled"} {
		t.Run(name, func(t *testing.T) {
			f := openUpload(t)
			f.python(t)
			query := ""
			switch name {
			case "unready":
				f.b.uploadReady = false
			case "protected":
				t.Setenv("GO_BATCH_SESSION_UID_ALLOWLIST", uploadOwner)
			case "batch":
				t.Setenv("BATCH_PIPELINE_ENABLED", "false")
			case "writer":
				t.Setenv("BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED", "false")
			case "record":
				query = "?recording_session_id=record"
			case "repair":
				query = "?repair_job_id=repair"
			case "byok":
				f.put(t, "users/"+uploadOwner, map[string]any{"byok": map[string]any{"active": true}, "new_free_transcription_grant": true})
			case "privacy":
				f.put(t, fmt.Sprintf("batch_pipeline_privacy/%x", sha256.Sum256([]byte(uploadOwner))), map[string]any{"blocked": true})
			case "prior":
				f.put(t, "users/"+uploadOwner+"/sync_content_ledger/"+item.Content, map[string]any{"status": "queued"})
			case "deleted":
				f.db.Mark(t, uploadOwner, map[string]any{"wipe_status": "pending"})
			case "outside":
				f.ramp(t, 0.01)
			case "malformed":
				f.ramp(t, "0")
			case "disabled":
				f.put(t, "users/"+uploadOwner, map[string]any{"private_cloud_sync_enabled": false, "new_free_transcription_grant": true})
			}
			f.bind(t)
			r := f.post(t, item, query)
			if r.Code != 503 && r.Code != 409 || f.owner(t)["batch_engine"] != "python" || len(f.objects.staged) != 0 {
				t.Fatalf("unsafe claim: %d %s", r.Code, r.Body)
			}
			f.counts(t, 0, 0)
		})
	}
}

// Production today: percent 0 and no go-batch-intake document. A deploy of this
// code must keep an enrolled owner closed, then keep it on Go whatever the percent.
func TestSyncUploadEnrolledOwnerIgnoresPercentButHonorsPause(t *testing.T) {
	f := openUpload(t)
	item := recordedUploads(t)[0]
	ownerPath := fmt.Sprintf("batch_pipeline_prod_owners/%x", sha256.Sum256([]byte(uploadOwner)))
	closed := func(name string) {
		t.Helper()
		r := f.post(t, item, "")
		p := f.owner(t)
		if r.Code != 503 || len(f.objects.staged) != 0 || p["batch_engine"] != "go" || p["batch_engine_epoch"] != int64(2) ||
			p["go_batch_handback_cursor"] != nil {
			t.Fatalf("%s: status %d, staged %d, owner %v", name, r.Code, len(f.objects.staged), p)
		}
		if f.db.Exists(t, "users/"+uploadOwner+"/sync_content_ledger/"+item.Content) {
			t.Fatalf("%s: wrote a receipt", name)
		}
	}
	// Current production values: percent 0, the new control absent.
	f.ramp(t, 0)
	if _, err := f.db.Raw.Doc("rollout_cohorts/go-batch-intake").Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	closed("production values")
	f.open(t, false)
	closed("explicit pause")
	f.put(t, "rollout_cohorts/go-batch-intake", map[string]any{"schema_version": 1, "environment": "prod", "open": "true"})
	closed("malformed pause")
	// An operator opens intake while the percent stays at zero.
	for _, percent := range []any{0, "0", nil, 0.01} {
		f.ramp(t, percent)
		if r := f.post(t, item, ""); r.Code != 202 {
			t.Fatalf("percent %v stopped an enrolled owner: %d %s", percent, r.Code, r.Body)
		}
		if p := f.owner(t); p["batch_engine"] != "go" || p["batch_engine_epoch"] != int64(2) || p["go_batch_handback_cursor"] != nil {
			t.Fatalf("percent %v parked the owner: %v", percent, p)
		}
	}
	f.put(t, ownerPath, map[string]any{"batch_engine": "go", "batch_engine_epoch": 2, "go_batch_external": true})
	f.counts(t, 1, len(item.Digests))
}

func TestSyncUploadTornFirstWAL(t *testing.T) {
	f := openUpload(t)
	f.python(t)
	out := f.post(t, recordedUploads(t)[3], "")
	if out.Code != 400 || !strings.Contains(out.Body.String(), "audio_decode_failed") ||
		f.owner(t)["batch_engine"] != "python" || len(f.objects.staged) > 0 {
		t.Fatalf("torn first upload: %d %s", out.Code, out.Body)
	}
	f.counts(t, 0, 0)
}
