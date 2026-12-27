// Package wiring exercises the dark composition root. This fixture is run
// explicitly because a production HTTP unit cannot import an adapter.
package wiring

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncstore"
	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const path = "/v2/sync-local-files"
const name = "wal_1800000000.bin"

type worker struct {
	stages, admissions atomic.Int32
	last               atomic.Pointer[api.Batch]
	staged, proceed    chan struct{}
	admitSession       func(context.Context, apix.Call, api.Batch) (api.AdmissionReceipt, error)
	lookupSession      func(context.Context, apix.Call, string) (api.Status, bool, error)
}

func (w *worker) Stage(ctx context.Context, c apix.Call, id string, f api.File, data []byte) (api.Object, error) {
	if fmt.Sprintf("%x", sha256.Sum256(data)) != f.SHA256 {
		return api.Object{}, fmt.Errorf("digest")
	}
	if w.stages.Add(1) == 1 && w.staged != nil {
		close(w.staged)
		select {
		case <-w.proceed:
		case <-ctx.Done():
			return api.Object{}, ctx.Err()
		}
	}
	return api.Object{File: f, Key: c.Tenant() + "/" + id + "/" + f.Name, Generation: 7}, nil
}
func (*worker) Recover(_ context.Context, _ apix.Call, _ api.Sparse, b []byte) ([]byte, error) {
	return b, nil
}
func (w *worker) Admit(ctx context.Context, c apix.Call, b api.Batch) (api.AdmissionReceipt, error) {
	w.admissions.Add(1)
	w.last.Store(&b)
	n := 3000
	if w.admitSession != nil {
		return w.admitSession(ctx, c, b)
	}
	return api.AdmissionReceipt{ContentID: b.ContentID, Status: api.Status{JobID: b.JobID, State: "queued", Segments: 1, Poll: &n}}, nil
}
func (w *worker) Lookup(ctx context.Context, c apix.Call, id string, _ bool) (api.Status, bool, error) {
	if w.lookupSession != nil && api.SessionHandle(id) {
		return w.lookupSession(ctx, c, id)
	}
	return api.Status{}, false, nil
}
func (*worker) Release(context.Context, apix.Call, string) error { return nil }
func (*worker) Run(context.Context, apix.Call, api.Task) (api.Outcome, error) {
	return api.Outcome{State: "done"}, nil
}
func (*worker) Play(_ context.Context, _ apix.Call, r api.PlaybackRequest) (api.Playback, error) {
	return api.Playback{State: "ready", Audio: []byte(r.FileID), ContentType: "audio/wav", Extension: "wav"}, nil
}
func (*worker) Retry(context.Context, apix.Call, api.Probe) (int, error) { return 0, nil }

func (*worker) RenewCustody(context.Context, apix.Call, string) error { return nil }

func (*worker) Preflight(context.Context, apix.Call, api.Batch) (api.Admission, error) {
	return api.Admission{}, nil
}

type fixture struct {
	db      docstoretest.Bench
	worker  *worker
	handler http.Handler
	owner   string
}

func open(t *testing.T) fixture {
	t.Helper()
	redis := redistest.Open(t, os.Getenv)
	db := docstoretest.Open(t)
	w := &worker{}
	store := api.Fenced[*docstore.Tx]{
		Ops: syncstore.New[*docstore.Tx](docstore.Doc),
		Read: func(ctx context.Context, c apix.Call, fn func(*docstore.Tx) error) error {
			err := db.Store.FencedRead(ctx, c, c.Tenant(), fn)
			if errors.Is(err, docstore.ErrOwnerDeleting) {
				return api.ErrDeleting
			}
			return err
		},
		Write: func(ctx context.Context, c apix.Call, fn func(*docstore.Tx) error) error {
			return db.Store.Fenced(ctx, c, c.Tenant(), fn)
		},
	}
	cache := api.RedisCache{Eval: func(ctx context.Context, c apix.Call, script, key string, args ...string) (int64, error) {
		if err := c.Err(); err != nil {
			return 0, err
		}
		v, err := redis.Do(ctx, append([]string{"EVAL", script, "1", key}, args...)...)
		return v.Int, err
	}}
	hub := syncreceipts.NewHub(redis, "", clock.System{})
	hubCtx, stopHub := context.WithCancel(t.Context())
	hubDone := make(chan struct{})
	go func() { hub.Run(hubCtx); close(hubDone) }()
	t.Cleanup(func() { stopHub(); <-hubDone })
	for deadline := time.Now().Add(5 * time.Second); !hub.Subscribed(); time.Sleep(10 * time.Millisecond) {
		if time.Now().After(deadline) {
			t.Fatal("receipt hub never subscribed")
		}
	}
	u, err := api.Unit(api.Ports{Store: store, Cache: cache, Clock: clock.Fixed{T: time.Unix(1800000000, 0)}, Secret: []byte("fixture"), Blobs: w, Processor: w, Aux: w, CaptureEnd: true, ReceiptWait: true,
		Receipts: syncreceipts.Waiter{Redis: redis, Hub: hub, Clock: clock.System{}, Window: 100 * time.Millisecond}})
	if err != nil {
		t.Fatal(err)
	}
	kit := apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	return fixture{db, w, kit.Handler(), redistest.Unique(t, "owner")}
}

func (f fixture) request(t *testing.T, uid, method, url, body string, headers map[string]string) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), method, url, strings.NewReader(body))
	req.Header.Set("Authorization", apitest.Bearer(uid))
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	w := httptest.NewRecorder()
	f.handler.ServeHTTP(w, req)
	return w
}

func upload(t *testing.T, data string) (string, map[string]string) {
	t.Helper()
	var b bytes.Buffer
	writer := multipart.NewWriter(&b)
	file, err := writer.CreateFormFile("files", name)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = file.Write([]byte(data)); err != nil {
		t.Fatal(err)
	}
	if err = writer.Close(); err != nil {
		t.Fatal(err)
	}
	return b.String(), map[string]string{"Content-Type": writer.FormDataContentType(), "X-App-Platform": "ios", "X-Device-Id-Hash": "01234567"}
}

func check(t *testing.T, w *httptest.ResponseRecorder, code int, contains string) {
	t.Helper()
	if w.Code != code || !strings.Contains(w.Body.String(), contains) {
		t.Fatalf("got %d %s, want %d %q", w.Code, w.Body.String(), code, contains)
	}
}

func TestCustody(t *testing.T) {
	f := open(t)
	body, h := upload(t, "\x01\x00\x00\x00a")
	url := path + "?conversation_id=conv&recording_session_id=%20session%20&audio_start_seconds=1799999999&audio_end_seconds=1800000100"
	w := f.request(t, f.owner, "POST", url, body, h)
	check(t, w, 202, `"status":"queued"`)
	b := f.worker.last.Load()
	if b.Conversation != "conv" || b.Session != "session" || *b.End != 1800000060 || b.Lane != "backfill" {
		t.Fatal(b)
	}
	check(t, f.request(t, f.owner, "POST", url, body, h), 202, b.JobID)
	if f.worker.stages.Load() != 1 || f.worker.admissions.Load() != 1 {
		t.Fatal("repeated effects")
	}
	check(t, f.request(t, f.owner, "GET", path+"/"+b.JobID, "", nil), 200, b.JobID)
	check(t, f.request(t, "other", "GET", path+"/"+b.JobID, "", nil), 404, "not found")
	check(t, f.request(t, f.owner, "POST", path+"/"+b.JobID+"/release-hold", "", nil), 200, "accepted")
	check(t, f.request(t, f.owner, "POST", path+"/receipts/wait", `{"job_ids":["`+b.JobID+`"]}`, nil), 200, `"fallback":["`+b.JobID)
	check(t, f.request(t, "other", "POST", url+"&repair_job_id="+b.JobID, body, h), 409, "sync_repair_bundle_changed")
	check(t, f.request(t, "other", "POST", url, body, h), 202, "queued")
	if b.JobID == f.worker.last.Load().JobID {
		t.Fatal("tenant collision")
	}
	row, err := f.db.Raw.Doc("users/" + f.owner + "/sync_http_jobs/" + b.JobID).Get(t.Context())
	if err != nil || row.Data()["objects"] == nil {
		t.Fatal(err)
	}
	f.db.Mark(t, f.owner, map[string]any{"wipe_status": "pending"})
	check(t, f.request(t, f.owner, "POST", url, body, h), 500, "local audio remains available")
	check(t, f.request(t, f.owner, "POST", path+"/receipts/wait", `{"job_ids":["`+b.JobID+`"]}`, nil), 503, "account_pending_deletion")
	if f.worker.stages.Load() != 2 {
		t.Fatal("fenced replay staged data")
	}
}

func TestConcurrentAdmission(t *testing.T) {
	f := open(t)
	handle := "bp_go_" + strings.Repeat("a", 64)
	f.worker.admitSession = func(_ context.Context, _ apix.Call, b api.Batch) (api.AdmissionReceipt, error) {
		return api.AdmissionReceipt{ContentID: b.ContentID, Status: api.Status{
			JobID: handle, State: "queued", Segments: 1, Poll: new(3000),
		}}, nil
	}
	f.worker.staged = make(chan struct{})
	f.worker.proceed = make(chan struct{})
	body, h := upload(t, "first")
	result := make(chan *httptest.ResponseRecorder, 1)
	go func() { result <- f.request(t, f.owner, "POST", path, body, h) }()
	select {
	case <-f.worker.staged:
	case w := <-result:
		t.Fatal(w.Body.String())
	case <-time.After(10 * time.Second):
		t.Fatal("no stage")
	}
	w := f.request(t, f.owner, "POST", path, body, h)
	close(f.worker.proceed)
	check(t, w, 409, "sync_content_in_progress")
	if strings.Contains(w.Body.String(), "job_id") || w.Header().Get("Retry-After") != "10" {
		t.Fatalf("staging conflict must be retryable without adopting a lease: %s", w.Body)
	}
	check(t, <-result, 202, handle)
	if f.worker.stages.Load() != 1 || f.worker.admissions.Load() != 1 {
		t.Fatal("double admit")
	}
}

func TestCaptureAndPlayback(t *testing.T) {
	f := open(t)
	body, h := upload(t, "hello")
	meta := fmt.Sprintf(`{"conversation_id":"conv","files":[{"name":"%s","sha256":"%x"}]}`, name, sha256.Sum256([]byte("hello")))
	target := "/v2/sync-capture-manifest"
	check(t, f.request(t, f.owner, "POST", target, meta, h), 403, "provenance")
	ref := f.db.Raw.Doc("users/" + f.owner + "/conversations/conv")
	if _, err := ref.Set(t.Context(), map[string]any{"client_device_id": "ios_01234567", "started_at": time.Unix(1800000000, 0), "audio_files": []any{map[string]any{"id": "new", "chunk_timestamps": []float64{1}, "legacy_ids": []string{"old"}}}}); err != nil {
		t.Fatal(err)
	}
	w := f.request(t, f.owner, "POST", target, meta, h)
	check(t, w, 200, "manifest")
	var token struct {
		Manifest string `json:"manifest"`
	}
	if err := json.Unmarshal(w.Body.Bytes(), &token); err != nil {
		t.Fatal(err)
	}
	h["X-Omi-Sync-Capture-Manifest"] = token.Manifest
	check(t, f.request(t, f.owner, "POST", target, strings.Replace(meta, "wal", "wal2", 1), h), 409, "claimed")
	check(t, f.request(t, f.owner, "POST", path+"?conversation_id=conv", strings.Replace(body, "hello", "world", 1), h), 422, "capture_manifest_mismatch")
	check(t, f.request(t, f.owner, "POST", path+"?conversation_id=conv", body, h), 202, `"lane":"fresh"`)
	check(t, f.request(t, f.owner, "PUT", path, meta, h), 204, "")
	h["X-Omi-Wal-Receipt"] = "lookup"
	check(t, f.request(t, f.owner, "PUT", path, meta, h), 202, "job_id")
	h["X-Omi-Shared-Receipt"] = "{}"
	check(t, f.request(t, f.owner, "POST", "/v2/capture-receipts/upload?conversation_id=conv", body, h), 409, "Capture receipt unavailable")
	base := "/v1/sync/audio/conv/"
	check(t, f.request(t, f.owner, "GET", base+"old", "", map[string]string{"Range": "bytes=0-2"}), 206, "new")
	check(t, f.request(t, f.owner, "GET", base+"urls", "", nil), 200, "audio_files")
	check(t, f.request(t, f.owner, "POST", base+"precache", "", nil), 200, "ready")
	check(t, f.request(t, f.owner, "GET", base+"missing", "", nil), 404, "Audio file")
	check(t, f.request(t, "other", "GET", base+"urls", "", nil), 404, "Conversation")
	if _, err := ref.Set(t.Context(), map[string]any{"is_locked": true}); err != nil {
		t.Fatal(err)
	}
	check(t, f.request(t, f.owner, "GET", base+"urls", "", nil), 402, "paid plan")
}

func TestCaptureEnd(t *testing.T) {
	f := open(t)
	payload := `{"recording_session_id":"r","end_type":"disconnect","pending_wals":2,"end_decided_at":99,"sent_at":100}`
	send := func(body string) *httptest.ResponseRecorder {
		return f.request(t, f.owner, "POST", "/v2/sync-capture-end", body, nil)
	}
	check(t, send(payload), 200, `"retry":true`)
	ref := f.db.Raw.Doc("users/" + f.owner + "/recording_sessions/r")
	if _, err := ref.Set(t.Context(), map[string]any{"uid": f.owner}); err != nil {
		t.Fatal(err)
	}
	check(t, send(payload), 200, `"accepted":true`)
	check(t, send(strings.Replace(payload, ":2", ":0", 1)), 200, "accepted")
	check(t, send(payload), 200, "accepted")
	check(t, send(strings.Replace(payload, "99", "999", 1)), 422, "Invalid capture end")
	snap, err := ref.Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	pending, err := snap.DataAt("capture_end.pending_wals")
	if err != nil || pending != int64(0) {
		t.Fatal(pending, err)
	}
}

func (*worker) Recovery(context.Context, apix.Call, api.Probe) (string, int64, error) {
	return "", 0, nil
}

func TestSparseReceipt(t *testing.T) {
	f := open(t)
	body, h := upload(t, "hello")
	h["X-Omi-Shared-Receipt"] = fmt.Sprintf(`{"conversation":"c","hour":1,"epoch":2,"first":0,"count":1,"root":"12345678-abcd-abcd-abcd-1234567890ab","name":"%s","sha256":"%x"}`, name, sha256.Sum256([]byte("hello")))
	url := "/v2/capture-receipts/upload?conversation_id=c"
	check(t, f.request(t, f.owner, "POST", url, body, h), 202, "queued")
	miss := f.request(t, f.owner, "POST", url, strings.Replace(body, "hello", "other", 1), h)
	check(t, miss, 409, "Capture receipt unavailable")
	if miss.Header().Get("X-Omi-Shared-Receipt") != "miss" || f.worker.admissions.Load() != 1 {
		t.Fatal(miss.Header())
	}
}

func TestMultiAndEmpty(t *testing.T) {
	f := open(t)
	var buf bytes.Buffer
	w := multipart.NewWriter(&buf)
	for _, file := range []string{name, "malformed", "wal_1800000000_u2.bin"} {
		part, err := w.CreateFormFile("files", file)
		if err != nil {
			t.Fatal(err)
		}
		if file != "malformed" {
			if _, err := part.Write([]byte{1, 0, 0, 0, 9}); err != nil {
				t.Fatal(err)
			}
		}
	}
	if err := w.Close(); err != nil {
		t.Fatal(err)
	}
	headers := map[string]string{"Content-Type": w.FormDataContentType()}
	check(t, f.request(t, f.owner, "POST", path, buf.String(), headers), 202, `"total_files":2`)
	if f.worker.last.Load().Objects[1].File.Name != "wal_u2_1800000000.bin" {
		t.Fatal("collision canonicalization")
	}
	check(t, f.request(t, f.owner, "POST", path, strings.Replace(buf.String(), name, "bad.wav", 1), headers), 400, "invalid_file")
	check(t, f.request(t, f.owner, "POST", path, strings.Replace(buf.String(), name, "bad_0.bin", 1), headers), 400, "invalid_capture_time")
	body, h := upload(t, "")
	check(t, f.request(t, f.owner, "POST", path, body, h), 200, "new_memories")
	if f.worker.stages.Load() != 2 || f.worker.admissions.Load() != 1 {
		t.Fatal("rejected bytes reached worker")
	}
}

func TestDeleteAfterStage(t *testing.T) {
	f := open(t)
	body, h := upload(t, "hello")
	f.worker.staged = make(chan struct{})
	f.worker.proceed = make(chan struct{})
	result := make(chan *httptest.ResponseRecorder, 1)
	go func() { result <- f.request(t, f.owner, "POST", path, body, h) }()
	select {
	case <-f.worker.staged:
	case w := <-result:
		t.Fatal(w.Body.String())
	case <-time.After(10 * time.Second):
		t.Fatal("no stage")
	}
	f.db.Mark(t, f.owner, map[string]any{"wipe_status": "pending"})
	close(f.worker.proceed)
	check(t, <-result, 500, "local audio remains available")
	if f.worker.admissions.Load() != 0 {
		t.Fatal("handoff after deletion")
	}
}

func TestQuarantinePlayback(t *testing.T) {
	f := open(t)
	ref := f.db.Raw.Doc("users/" + f.owner + "/conversations/conv")
	for key, value := range map[string]any{"pre_pairing_quarantined": true, "home_hidden_reason": "pre_account_untrusted_capture"} {
		if _, err := ref.Set(t.Context(), map[string]any{key: value, "is_locked": true}); err != nil {
			t.Fatal(err)
		}
		for action, method := range map[string]string{"urls": "GET", "precache": "POST", "file": "GET"} {
			check(t, f.request(t, f.owner, method, "/v1/sync/audio/conv/"+action, "", nil), 404, "Conversation not found")
		}
	}
}
