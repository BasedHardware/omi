package main

import (
	"fmt"
	"net"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func captureFixture(t *testing.T) (docstoretest.Bench, string, string) {
	t.Helper()
	fs := docstoretest.Open(t)
	cfg := redistest.Config(t, os.Getenv)
	host, port, err := net.SplitHostPort(cfg.Addr)
	if err != nil {
		t.Fatal(err)
	}
	project := strings.Split(fs.Raw.Doc("test/doc").Path, "/")[1]
	uid := redistest.Unique(t, "uid-test-capture-")
	keys, token := firebaseFixture(t, project, uid)
	t.Setenv("APID_FIREBASE_JWKS_FILE", keys)
	t.Setenv("REDIS_DB_HOST", host)
	t.Setenv("REDIS_DB_PORT", port)
	t.Setenv("REDIS_DB_PASSWORD", cfg.Password)
	t.Setenv("FIRESTORE_PROJECT", project)
	t.Setenv("OMI_FLAGS_FIRESTORE_PROJECT", project)
	t.Setenv("ENCRYPTION_SECRET", "synthetic-capture-receipts-key-0123456789")
	t.Setenv("AUDIO_CUSTODY_FRAMED_PERCENT", "0")
	t.Setenv("OMI_ENV_STAGE", "local")
	t.Setenv("SYNC_CONTENT_ID_SECRET", "synthetic-capture-manifest-key-0123456789")
	t.Setenv("RECORD_TOKEN_LEASE_MODE", "serve")
	t.Setenv("RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT", "100")
	t.Setenv("SYNC_UPLOAD_WATERMARK_ENABLED", "true")
	t.Setenv("PIPELINE_LEDGER", "true")
	return fs, uid, token
}

func TestCaptureRoutes(t *testing.T) {
	fs, uid, token := captureFixture(t)
	now := time.Now().UTC()
	for path, row := range map[string]map[string]any{
		"conversations/c":      {"started_at": now, "client_device_id": "ios_abcdef01"},
		"recording_sessions/s": {"uid": uid, "conversation_id": "c"},
		"pipeline_ledger/c":    {"stage": "started"},
	} {
		if _, e := fs.Raw.Doc("users/"+uid+"/"+path).Set(t.Context(), row); e != nil {
			t.Fatal(e)
		}
	}
	requests := map[string]string{
		"receipts": `{"conversation":"c","count":2,"epoch":1,"first":11,"hour":1,"root":"00000000-0000-4000-8000-000000000001"}`,
		"end":      `{"recording_session_id":"s","end_type":"disconnect","end_decided_at":100,"sent_at":100,"pending_wals":0}`,
		"manifest": fmt.Sprintf(`{"conversation_id":"c","files":[{"name":"wal_%d.bin","sha256":"%s"}]}`, now.Unix(), strings.Repeat("a", 64)),
	}
	for suffix, body := range requests {
		path := "/v2/sync-capture-" + suffix
		if suffix == "receipts" {
			path = "/v2/capture-receipts"
		}
		b := &batch{}
		t.Cleanup(func() {
			if e := b.close(); e != nil {
				t.Error(e)
			}
		})
		server, e := b.server(t.Context(), options{mode: ModeRoutes, names: []string{"synchttp-capture-" + suffix}, writes: map[RouteKey]bool{{"POST", path}: true}}, registeredUnits())
		if e != nil {
			t.Fatal(e)
		}
		r := httptest.NewRequestWithContext(t.Context(), "POST", path, strings.NewReader(body))
		r.Header.Set("Authorization", "Bearer "+token)
		r.Header.Set("X-App-Platform", "ios")
		r.Header.Set("X-Device-Id-Hash", "abcdef01")
		r.Header.Set("Content-Type", "application/json")
		w := httptest.NewRecorder()
		server.Handler().ServeHTTP(w, r)
		if w.Code != 200 || !strings.Contains(w.Body.String(), map[string]string{"receipts": `"ranges":[]`, "end": `"accepted":true`, "manifest": `"manifest":"`}[suffix]) {
			t.Fatalf("%s: %d %s", path, w.Code, w.Body)
		}
		if suffix == "receipts" {
			v, getErr := b.redis.Do(t.Context(), "GET", "rl:capture_coverage:query:"+uid)
			if getErr != nil || v.Str != "1" {
				t.Fatalf("coverage charge = %v, %v", v, getErr)
			}
		}
	}
	ledger, err := fs.Raw.Doc("users/" + uid + "/pipeline_ledger/c").Get(t.Context())
	if err != nil || ledger.Data()["end_type"] != "unknown" {
		t.Fatalf("missing ledger end: %v", err)
	}
}

func playbackFixture(t *testing.T) {
	t.Helper()
	t.Setenv("AUDIO_MERGE_DISPATCH_MODE", "cloud_tasks")
	t.Setenv("SYNC_TASKS_PROJECT", "demo-playback")
	t.Setenv("SYNC_TASKS_LOCATION", "us-central1")
	t.Setenv("SYNC_TASKS_INVOKER_SA", "test@example.invalid")
	t.Setenv("AUDIO_MERGE_TASKS_QUEUE", "audio")
	t.Setenv("AUDIO_MERGE_HANDLER_URL", "https://example.invalid/v2/audio-merge-jobs/run")
	t.Setenv("PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED", "false")
}

func TestCaptureCombinedSelection(t *testing.T) {
	playbackFixture(t)
	_, _, token := captureFixture(t)
	const admin = "synthetic-device-diagnostic-key-0123456789"
	t.Setenv("ADMIN_KEY", admin)
	t.Setenv("OMI_ENV_STAGE", "dev")
	b := &batch{}
	t.Cleanup(func() {
		if err := b.close(); err != nil {
			t.Error(err)
		}
	})
	names := []string{"synchttp-audio-urls", "synchttp-audio-precache", "synchttp-capture-end", "synchttp-capture-manifest", "synchttp-capture-receipts", "synchttp-held-manifest", "synchttp-held-audio", "synchttp-held-commit", "device-diagnostics", "device-diagnostics-read", "chunk-diagnostics"}
	writes := map[RouteKey]bool{}
	for _, path := range []string{"/v2/sync-capture-end", "/v2/sync-capture-manifest", "/v2/capture-receipts", "/v2/sync-local-files/held-audio/commit", "/v1/mobile/device-diagnostics", "/v1/mobile/chunk-diagnostics"} {
		writes[RouteKey{"POST", path}] = true
	}
	writes[RouteKey{"GET", "/v1/sync/audio/{conversation_id}/urls"}] = true
	writes[RouteKey{"POST", "/v1/sync/audio/{conversation_id}/precache"}] = true
	srv, err := b.server(t.Context(), options{mode: ModeRoutes, names: names, writes: writes}, registeredUnits())
	if err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		method, path string
		status       int
		match        string
	}{
		{"GET", "/v1/sync/audio/absent/urls", 404, "Conversation not found"},
		{"POST", "/v1/sync/audio/absent/precache", 404, "Conversation not found"},
		{"GET", "/v2/sync-local-files/held-audio", 200, "units"},
		{"POST", "/v2/sync-local-files/held-audio/commit", 422, "segment_ids"},
		{"GET", "/v2/sync-local-files/held-audio/missing/audio", 404, "held_unit_not_found"},
		{"GET", "/v1/admin/device-diagnostics/invalid", 404, "Ticket not found"},
		{"POST", "/v1/mobile/device-diagnostics", 422, "bundle_base64"},
		{"POST", "/v1/mobile/chunk-diagnostics", 422, "Invalid technical report"},
	} {
		body := ""
		if tc.method == "POST" {
			body = "{}"
		}
		req := httptest.NewRequestWithContext(t.Context(), tc.method, tc.path, strings.NewReader(body))
		req.Header.Set("Content-Type", "application/json")
		if strings.HasPrefix(tc.path, "/v1/admin/") {
			req.Header.Set("X-Admin-Key", admin)
		} else {
			req.Header.Set("Authorization", "Bearer "+token)
		}
		w := httptest.NewRecorder()
		srv.Handler().ServeHTTP(w, req)
		if w.Code != tc.status || !strings.Contains(w.Body.String(), tc.match) {
			t.Errorf("%s: %d %s", tc.path, w.Code, w.Body)
		}
	}
}

func TestCaptureUnitsOutsideRollout(t *testing.T) {
	for _, pattern := range []string{"values*.yaml", "routes/*", "*.json", "templates/*.yaml"} {
		files, err := filepath.Glob("../../deploy/apid/" + pattern)
		if err != nil || len(files) == 0 {
			t.Fatalf("%s: no rollout files, %v", pattern, err)
		}
		for _, file := range files {
			data, err := os.ReadFile(file)
			if err != nil {
				t.Fatal(err)
			}
			for _, key := range []string{"synchttp-audio-", "/v1/sync/audio/", "synchttp-capture-", "synchttp-held-audio", "synchttp-held-commit", "device-diagnostics", "chunk-diagnostics", "/v2/sync-capture-", "/v2/capture-receipts", "/v2/sync-local-files/held-audio/"} {
				if strings.Contains(string(data), key) {
					t.Errorf("%s includes %s", file, key)
				}
			}
		}
	}
}
