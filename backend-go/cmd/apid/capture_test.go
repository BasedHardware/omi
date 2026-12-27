package main

import (
	"fmt"
	"net"
	"net/http/httptest"
	"os"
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
	const admin = "synthetic-admin-capture-0123456789"
	t.Setenv("ADMIN_KEY", admin)
	t.Setenv("ADMIN_KEY_AUTH_ENABLED", "true")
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
		for _, bearer := range []string{token, admin + uid} {
			r := httptest.NewRequestWithContext(t.Context(), "POST", path, strings.NewReader(body))
			r.Header.Set("Authorization", "Bearer "+bearer)
			r.Header.Set("X-App-Platform", "ios")
			r.Header.Set("X-Device-Id-Hash", "abcdef01")
			r.Header.Set("Content-Type", "application/json")
			w := httptest.NewRecorder()
			server.Handler().ServeHTTP(w, r)
			if w.Code != 200 || !strings.Contains(w.Body.String(), map[string]string{"receipts": `"ranges":[]`, "end": `"accepted":true`, "manifest": `"manifest":"`}[suffix]) {
				t.Fatalf("%s: %d %s", path, w.Code, w.Body)
			}
		}
		if suffix == "receipts" {
			v, err := b.redis.Do(t.Context(), "GET", "rl:capture_coverage:query:"+uid)
			if err != nil || v.Str != "2" {
				t.Fatalf("coverage counter %v %v", v, err)
			}
		}
	}
}
