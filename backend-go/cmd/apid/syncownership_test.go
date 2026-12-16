package main

import (
	"crypto/sha256"
	"fmt"
	"strings"
	"sync"
	"testing"
)

func (f *uploads) ramp(t *testing.T, percent any) {
	t.Helper()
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

func TestSyncUploadResumeSealedHandback(t *testing.T) {
	f := openUpload(t)
	item := recordedUploads(t)[0]
	retry := func() {
		t.Helper()
		r := f.post(t, item, "")
		if r.Code != 503 || len(f.objects.staged) != 0 {
			t.Fatalf("handback accepted bytes: %d %s", r.Code, r.Body)
		}
	}
	for _, percent := range []any{nil, "0", 0.01} {
		f.ramp(t, percent)
		retry()
		if f.owner(t)["batch_engine"] != "go" {
			t.Fatal("unobserved rollback moved owner")
		}
	}
	if _, err := f.b.audioPool.Exec(t.Context(), "INSERT INTO queue_tenants(uid) VALUES ($1)", uploadOwner); err != nil {
		t.Fatal(err)
	}
	if _, err := f.b.audioPool.Exec(t.Context(), `INSERT INTO session_external_receipts(uid,content_id,epoch,handle,keys,committed,cancelled)
		SELECT $1,lpad(to_hex(i),64,'0'),2,'bp_go_'||lpad(to_hex(i),64,'0'),ARRAY['part'],true,i=1
		FROM generate_series(1,101) AS i`, uploadOwner); err != nil {
		t.Fatal(err)
	}
	f.ramp(t, 0)
	retry()
	ledger := "users/" + uploadOwner + "/sync_content_ledger/"
	if p := f.owner(t); p["batch_engine"] != "to_python" || p["go_batch_handback_cursor"] != fmt.Sprintf("%064x", 100) ||
		f.db.Exists(t, ledger+fmt.Sprintf("%064x", 101)) {
		t.Fatal("expected one sealed page")
	}
	f.bind(t)
	f.ramp(t, 100)
	retry()
	if f.owner(t)["batch_engine"] != "to_python" || !f.db.Exists(t, ledger+fmt.Sprintf("%064x", 101)) {
		t.Fatal("did not resume parked owner")
	}
	retry()
	if p := f.owner(t); p["batch_engine"] != "python" || p["batch_engine_epoch"] != int64(3) || p["go_batch_external"] != nil {
		t.Fatalf("handback incomplete: %v", p)
	}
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
