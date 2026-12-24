package main

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const migrationPath = "/v1/users/migration/batch-requests"

func TestSyncDarkSelection(t *testing.T) {
	reg := registeredUnits()
	for key, name := range map[RouteKey]string{
		{"POST", migrationPath}:          userstail.MigrationName,
		{"POST", "/v1/sync-local-files"}: synchttp.UploadName,
		{"POST", "/v2/sync-local-files"}: synchttp.UploadName,
		{"PUT", "/v2/sync-local-files"}:  synchttp.UploadName,
	} {
		if _, err := reg.resolve(ModeReadOnly, []string{name}); err == nil {
			t.Fatalf("%s available read-only", name)
		}
		selected, err := reg.resolveRoutes(ModeRoutes, []string{name}, map[RouteKey]bool{key: true})
		if err != nil || len(selected) != 1 || len(selected[0].Declaration.Routes) != 1 {
			t.Fatalf("selection for %v: %v", key, err)
		}
		r := selected[0].Declaration.Routes[0]
		if r.Method != key.Method || r.Pattern != key.Pattern {
			t.Fatalf("unexpected sibling for %v", key)
		}
	}
}

func TestSyncMigrationBatch(t *testing.T) {
	db := docstoretest.Open(t)
	b := batch{docs: db.Store, secret: strings.Repeat("x", 32)}
	selected, err := registeredUnits().resolveRoutes(ModeRoutes, []string{userstail.MigrationName}, map[RouteKey]bool{{"POST", migrationPath}: true})
	if err != nil {
		t.Fatal(err)
	}
	u, err := selected[0].bind(&b)
	if err != nil {
		t.Fatal(err)
	}
	handler := apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
	const root = "users/" + uploadOwner + "/"
	put := func(path string, data map[string]any) {
		t.Helper()
		if _, e := db.Raw.Doc(root+path).Set(t.Context(), data); e != nil {
			t.Fatal(e)
		}
	}
	get := func(path string) map[string]any {
		t.Helper()
		s, e := db.Raw.Doc(root + path).Get(t.Context())
		if e != nil {
			t.Fatal(e)
		}
		return s.Data()
	}
	request := func(body string, code int, want string) {
		t.Helper()
		r := httptest.NewRequestWithContext(t.Context(), "POST", migrationPath, strings.NewReader(body))
		r.Header.Set("Authorization", apitest.Bearer(uploadOwner))
		r.Header.Set("Content-Type", "application/json")
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		if w.Code != code || !strings.Contains(w.Body.String(), want) {
			t.Fatalf("migration: %d %s", w.Code, w.Body)
		}
	}
	const conversation = "conversations/c"
	const photo = conversation + "/photos/p"
	const run = "conversations_v3_backfill_runs/r"
	const prior = run + "/conversations_v3_rederive_priors/donor"
	put("messages/a", map[string]any{"text": "chat"})
	put("memories/b", map[string]any{"content": "memory"})
	put(conversation, map[string]any{"transcript_segments": []any{map[string]any{"text": "words"}}, "sync_merged_from": []string{"donor"}})
	put(photo, map[string]any{"base64": "image"})
	put(run, map[string]any{"mode": "rederive-live"})
	put(prior, map[string]any{"raw": map[string]any{"transcript_segments": "old"}})
	const body = `{"requests":[{"type":"chat","id":"a","target_level":"enhanced"},{"type":"memory","id":"b","target_level":"enhanced"},{"type":"conversation","id":"c","target_level":"enhanced"}]}`
	request(body, 200, `"status":"ok"`)
	codec := crypt.New(b.secret)
	for _, test := range []struct{ path, key, want string }{{"messages/a", "text", "chat"}, {"memories/b", "content", "memory"}, {photo, "base64", "image"}} {
		row := get(test.path)
		value, ok := row[test.key].(string)
		if !ok {
			t.Fatalf("missing %s", test.key)
		}
		plain, e := codec.Open(uploadOwner, value)
		if e != nil || string(plain) != test.want || row["data_protection_level"] != "enhanced" {
			t.Fatalf("migration failed for %s", test.path)
		}
	}
	row := get(conversation)
	encoded, err := json.Marshal(row["transcript_segments"])
	if err != nil {
		t.Fatal(err)
	}
	text, err := codec.DecodeText(uploadOwner, crypt.Transcript{Segments: encoded, Compressed: true})
	if err != nil || text != "words" || get(prior)["purged"] != "protection" || get(prior)["raw"] != nil {
		t.Fatalf("conversation migration: %q %v", text, err)
	}
	request(body, 200, `"status":"ok"`)
	if get(conversation)["transcript_segments"] != row["transcript_segments"] {
		t.Fatal("retry changed ciphertext")
	}
	request(strings.ReplaceAll(body, "enhanced", "standard"), 200, `"status":"ok"`)
	if get(photo)["base64"] != "image" || get("messages/a")["text"] != "chat" {
		t.Fatal("standard migration lost original data")
	}
	request(`{"requests":[{}]}`, 422, "requests")
	request(`{"requests":[{"type":"other","id":"a","target_level":"enhanced"}]}`, 500, "Unknown object type for migration")
	put(conversation, map[string]any{"transcript_segments": map[string]any{"format": "unknown"}})
	request(body, 500, "Failed to migrate batch of type conversation")
	if get(conversation)["data_protection_level"] != nil || get(photo)["base64"] != "image" {
		t.Fatal("partial migration of an unreadable conversation")
	}

	// A broken last page leaves the parent and prior unchanged. Retry
	// must keep the completed ciphertext and finish all 501 photos.
	const album = `{"requests":[{"type":"conversation","id":"album","target_level":"enhanced"}]}`
	const parent = "conversations/album"
	const photos = parent + "/photos/"
	const albumPrior = run + "/conversations_v3_rederive_priors/album"
	put(parent, map[string]any{"data_protection_level": "standard"})
	put(albumPrior, map[string]any{"raw": map[string]any{"data_protection_level": "standard"}})
	writer := db.Raw.BulkWriter(t.Context())
	for i := range 500 {
		if _, writeErr := writer.Set(db.Raw.Doc(fmt.Sprintf("%s%03d", root+photos, i)), map[string]any{"base64": "image"}); writeErr != nil {
			t.Fatal(writeErr)
		}
	}
	writer.End()
	put(photos+"500", map[string]any{"base64": 42})
	request(album, 500, "Failed to migrate batch of type conversation")
	first := get(photos + "000")["base64"]
	if first == "image" || get(parent)["data_protection_level"] != "standard" || get(albumPrior)["purged"] != nil {
		t.Fatal("failed page should retain earlier pages without finalizing the parent or its prior")
	}
	put(photos+"500", map[string]any{"base64": "last"})
	request(album, 200, `"status":"ok"`)
	if first != get(photos + "000")["base64"] || get(parent)["data_protection_level"] != "enhanced" || get(albumPrior)["purged"] != "protection" {
		t.Fatal("retry replayed a completed photo or failed to finalize")
	}
	rows, readErr := db.Raw.Collection(root + parent + "/photos").Documents(t.Context()).GetAll()
	if readErr != nil || len(rows) != 501 {
		t.Fatalf("photos: %d %v", len(rows), readErr)
	}

	for i, row := range rows {
		want := "image"
		if i == 500 {
			want = "last"
		}
		payload, ok := row.Data()["base64"].(string)
		if !ok {
			t.Fatalf("photo %d lost payload", i)
		}
		plain, e := codec.Open(uploadOwner, payload)
		if e != nil || string(plain) != want || row.Data()["data_protection_level"] != "enhanced" {
			t.Fatalf("unprotected photo %d", i)
		}
	}

	db.Mark(t, uploadOwner, map[string]any{"wipe_status": "pending"})
	request(strings.ReplaceAll(body, "enhanced", "standard"), 500, "Failed to migrate batch of type chat")
	if get("messages/a")["data_protection_level"] != "enhanced" {
		t.Fatal("wrote through deletion marker")
	}
}

func receiptProbe(t *testing.T, f *uploads, item uploadFixture) func(string, string, string, int) *httptest.ResponseRecorder {
	t.Helper()
	var claims []synchttp.Claim
	for name, raw := range item.Files {
		claims = append(claims, synchttp.Claim{Name: name, SHA256: fmt.Sprintf("%x", sha256.Sum256(raw))})
	}
	payload, err := json.Marshal(synchttp.Probe{Conversation: "-", Files: claims})
	if err != nil {
		t.Fatal(err)
	}
	return func(method, path, header string, want int) *httptest.ResponseRecorder {
		t.Helper()
		r := httptest.NewRequestWithContext(t.Context(), method, path, strings.NewReader(string(payload)))
		r.Header.Set("Authorization", apitest.Bearer(uploadOwner))
		r.Header.Set("Content-Type", "application/json")
		if header != "" {
			r.Header.Set(header, "lookup")
		}
		w := httptest.NewRecorder()
		f.handler.ServeHTTP(w, r)
		if w.Code != want {
			t.Fatalf("%s %s: %d %s", method, path, w.Code, w.Body)
		}
		return w
	}
}

func TestSyncUploadCompatibility(t *testing.T) {
	f := openUpload(t)
	f.b.redis = redistest.Open(t, os.Getenv)
	f.python(t)
	f.bind(t)
	item := recordedUploads(t)[0]
	probe := receiptProbe(t, &f, item)
	old := probe(http.MethodPost, "/v1/sync-local-files", "", 410)
	if old.Header().Get("Deprecation") != "true" || !strings.Contains(old.Header().Get("Link"), "/v2/sync-local-files") ||
		!strings.Contains(old.Body.String(), "sync_v1_retired") {
		t.Fatal("missing v1 retirement response")
	}
	const path = "/v2/sync-local-files"
	const receipt = "X-Omi-Wal-Receipt"
	probe(http.MethodPut, path, "", 204)
	probe(http.MethodPut, path, receipt, 204)
	probe(http.MethodPut, path, "X-Omi-Wal-Coverage-Recovery", 503)
	for _, key := range userstail.BYOKHeaders() {
		probe(http.MethodPost, path, key, 503)
	}
	if f.owner(t)["batch_engine"] != "python" || len(f.objects.staged) != 0 {
		t.Fatal("probe took custody")
	}
	if r := f.post(t, item, ""); r.Code != 202 {
		t.Fatalf("upload: %d %s", r.Code, r.Body)
	}
	got := probe(http.MethodPut, path, receipt, 202)
	if got.Header().Get(receipt) != "found" || !strings.Contains(got.Body.String(), fmt.Sprint(item.Start["job_id"])) {
		t.Fatalf("wrong receipt: %s", got.Body)
	}
	f.counts(t, 1, len(item.Digests))
}

func TestSyncOrdinaryWAL(t *testing.T) {
	for _, tc := range []struct {
		journal, recovered string
		ordinary           bool
	}{{"fresh", "0", true}, {"recovered", "1", false}, {"mixed", "0", false}, {"fresh", "1", false}} {
		b := synchttp.Batch{Files: []synchttp.File{{Name: "source"}}, Headers: map[string][]string{
			"X-Omi-Upload-Journal-Recovery": {tc.journal}, "X-Omi-Upload-Recovered": {tc.recovered}}}
		if b.OrdinaryWAL() != tc.ordinary {
			t.Errorf("wrong classification for %v", tc)
		}
	}
}

func TestCaptureDeletionWALReceipt(t *testing.T) {
	f := openUpload(t)
	f.b.redis = redistest.Open(t, os.Getenv)
	f.put(t, "rollout_cohorts/_ramp_capture_deletion_fence", map[string]any{"mode": "on", "schema_version": 1})
	f.bind(t)
	item := recordedUploads(t)[0]
	if got := f.post(t, item, ""); got.Code != 202 {
		t.Fatal(got.Code, got.Body)
	}
	// Simulate the committed revision, before any SQL deletion notice.
	if _, err := f.b.audioPool.Exec(t.Context(), `UPDATE sessions SET conversation_id=session_id,revision=1,flushed=1,dirty_since=NULL;
 UPDATE session_chunks SET state='complete',result='{}',result_revision=1 WHERE state='pending'`); err != nil {
		t.Fatal(err)
	}
	var sid string
	if err := f.b.audioPool.QueryRow(t.Context(), "SELECT session_id FROM sessions LIMIT 1").Scan(&sid); err != nil {
		t.Fatal(err)
	}
	probe := receiptProbe(t, &f, item)
	const path = "/v2/sync-local-files"
	const receipt = "X-Omi-Wal-Receipt"

	if got := probe(http.MethodPut, path, receipt, 202); !strings.Contains(got.Body.String(), "completed") {
		t.Fatal(got.Body)
	}
	f.put(t, "users/"+uploadOwner+"/deleted_conversations/"+sid, map[string]any{"deleted": true})
	for _, w := range []*httptest.ResponseRecorder{probe(http.MethodPut, path, receipt, 503), f.post(t, item, "")} {
		if w.Code != 503 || w.Header().Get(receipt) != "" || !strings.Contains(w.Body.String(), "sync_capture_deletion_pending") || strings.Contains(w.Body.String(), "job_id") {
			t.Fatalf("stale receipt: %d %s", w.Code, w.Body)
		}
	}
}
