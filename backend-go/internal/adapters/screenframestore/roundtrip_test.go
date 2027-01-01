package screenframestore

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"image"
	"image/png"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"net/textproto"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const testOwner = "uid-test-owner"
const testBucket = "fixture-screens"

type rig struct {
	bench   docstoretest.Bench
	handler http.Handler
	store   Store
	objects *MemoryObjects
}

func makeRig(t *testing.T) rig {
	t.Helper()
	bench := docstoretest.Open(t)
	t0 := clock.Fixed{T: time.Date(2026, 12, 10, 0, 1, 0, 0, time.UTC)}
	store := Store{Docs: bench.Store, Clock: t0}
	objects := NewMemoryObjects(t0)
	unit := screenframes.Unit(screenframes.Ports{
		Activity: store, Requests: store, Promotions: store, Screenshots: store,
		Objects: objects, Bucket: testBucket, NewID: func() string { return "test-id" },
	})
	kit, err := apitest.Mount(unit, apitest.Deps{ActivityHook: apitest.IgnoreActivity, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	if err != nil {
		t.Fatal(err)
	}
	return rig{bench, kit.Handler(), store, objects}
}

func callRoute(ctx context.Context, h http.Handler, method, path, owner, content string, body []byte) *httptest.ResponseRecorder {
	req := httptest.NewRequestWithContext(ctx, method, path, bytes.NewReader(body))
	if owner != "" {
		req.Header.Set("Authorization", apitest.Bearer(owner))
	}
	if content != "" {
		req.Header.Set("Content-Type", content)
	}
	resp := httptest.NewRecorder()
	h.ServeHTTP(resp, req)
	return resp
}

func (r rig) want(t *testing.T, method, path, owner, body string, status int) []byte {
	t.Helper()
	res := callRoute(t.Context(), r.handler, method, path, owner, "application/json", []byte(body))
	if res.Code != status {
		t.Fatalf("%s %s returned %d, want %d: %s", method, path, res.Code, status, res.Body.String())
	}
	return res.Body.Bytes()
}

func (r rig) seed(t *testing.T, path string, fields map[string]any) {
	t.Helper()
	if _, err := r.bench.Raw.Doc(path).Set(t.Context(), fields); err != nil {
		t.Fatal(err)
	}
}

func jsonBody[T any](t *testing.T, body []byte) T {
	t.Helper()
	var v T
	if err := json.Unmarshal(body, &v); err != nil {
		t.Fatal(err)
	}
	return v
}

func createFrame(t *testing.T, r rig) screenframes.FrameRequest {
	t.Helper()
	const body = `{"device_id":"desktop","dedupe_key":"intent","conversation_id":"note"}`
	first := jsonBody[screenframes.Envelope](t, r.want(t, http.MethodPost, "/v1/frame-requests", testOwner, body, http.StatusOK))
	duplicate := jsonBody[screenframes.Envelope](t, r.want(t, http.MethodPost, "/v1/frame-requests", testOwner, body, http.StatusOK))
	if first.Deduplicated || !duplicate.Deduplicated || first.Request.ID != duplicate.Request.ID {
		t.Fatal("creation retries did not reuse the request")
	}
	return first.Request
}

func uploadFrame(t *testing.T, r rig, path string) screenframes.FrameRequest {
	t.Helper()
	var req bytes.Buffer
	writer := multipart.NewWriter(&req)
	part, err := writer.CreatePart(textproto.MIMEHeader{
		"Content-Disposition": {`form-data; name="file"; filename="frame.png"`}, "Content-Type": {"image/png"},
	})
	if err != nil {
		t.Fatal(err)
	}
	if err := png.Encode(part, image.NewRGBA(image.Rect(0, 0, 2, 2))); err != nil {
		t.Fatal(err)
	}
	if err := writer.Close(); err != nil {
		t.Fatal(err)
	}
	path += "/upload?device_id=desktop&account_generation=0"
	response := callRoute(t.Context(), r.handler, http.MethodPost, path, testOwner, writer.FormDataContentType(), req.Bytes())
	if response.Code != http.StatusOK {
		t.Fatalf("upload returned %d: %s", response.Code, response.Body.String())
	}
	return jsonBody[screenframes.Envelope](t, response.Body.Bytes()).Request
}

func TestUploadChecksGenerationBeforeImageType(t *testing.T) {
	t.Parallel()
	r := makeRig(t)
	const path = "/v1/frame-requests/r/upload?device_id=d&account_generation="
	const form = "--b\r\nContent-Disposition: form-data; name=\"file\"; filename=\"x.txt\"\r\nContent-Type: text/plain\r\n\r\nx\r\n--b--\r\n"
	for gen, want := range map[string]int{"0": 415, "1": 404} {
		res := callRoute(t.Context(), r.handler, "POST", path+gen, testOwner, "multipart/form-data; boundary=b", []byte(form))
		if res.Code != want {
			t.Fatalf("generation %s returned %d: %s", gen, res.Code, res.Body.String())
		}
	}
}

func TestFrameRequestThroughPhotoRead(t *testing.T) {
	t.Parallel()
	r := makeRig(t)
	r.seed(t, "users/"+testOwner+"/conversations/note", map[string]any{"id": "note"})
	row := createFrame(t, r)
	base := "/v1/frame-requests/" + row.ID
	r.want(t, http.MethodGet, "/v1/frame-requests/status/"+row.ID, "uid-test-other", "", http.StatusNotFound)
	r.want(t, http.MethodGet, "/v1/frame-requests/status/"+row.ID+"?account_generation=1", testOwner, "", http.StatusNotFound)
	r.want(t, http.MethodPost, base+"/state", testOwner, `{"device_id":"other","state":"claimed"}`, http.StatusForbidden)
	r.want(t, http.MethodPost, base+"/state", testOwner, `{"device_id":"desktop","state":"claimed"}`, http.StatusOK)
	uploaded := uploadFrame(t, r, base)
	if uploaded.State != screenframes.Uploaded || uploaded.Storage == nil || uploaded.Bytes < 1 {
		t.Fatalf("upload response = %+v", uploaded)
	}
	checkConcurrentPromotion(t, r, base)
	call := apitest.CallForTest(t, testOwner)
	if _, err := r.objects.Read(t.Context(), call, screenframes.Object{Owner: testOwner, Key: *uploaded.Storage}); err == nil {
		t.Fatal("temporary object remains after promotion")
	}
	path := "/v1/conversations/note/photos/" + row.ID + "/image"
	data := r.want(t, http.MethodGet, path, testOwner, "", http.StatusOK)
	if len(data) < 2 || data[0] != 255 || data[1] != 216 {
		t.Fatal("image endpoint did not return canonical JPEG bytes")
	}
	r.want(t, http.MethodGet, path, "uid-test-other", "", http.StatusNotFound)
}

func checkConcurrentPromotion(t *testing.T, r rig, base string) {
	t.Helper()
	const body = `{"device_id":"desktop","conversation_id":"note"}`
	responses := make(chan *httptest.ResponseRecorder, 2)
	for range cap(responses) {
		go func() {
			responses <- callRoute(t.Context(), r.handler, http.MethodPost, base+"/promote", testOwner, "application/json", []byte(body))
		}()
	}
	for range cap(responses) {
		response := <-responses
		if response.Code != http.StatusOK {
			t.Fatalf("promote returned %d: %s", response.Code, response.Body.String())
		}
		row := jsonBody[screenframes.Envelope](t, response.Body.Bytes()).Request
		if row.State != screenframes.Attached || !row.Created.Equal(row.Expires) {
			t.Fatalf("promotion response = %+v", row)
		}
	}
}

func TestSyncRoundTripAndDeletionFence(t *testing.T) {
	t.Parallel()
	r := makeRig(t)
	const payload = `{"rows":[
		{"id":1,"clientDeviceId":"desktop","timestamp":"2026-12-10T23:59:59.999Z","appName":"Old"},
		{"id":1,"clientDeviceId":"desktop","timestamp":"2026-12-10T23:59:59.999Z","appName":"Editor","captureEligible":true},
		{"id":2,"clientDeviceId":"desktop","timestamp":"2026-12-11T00:00:00Z","appName":"Other"}]}`
	out := r.want(t, http.MethodPost, "/v1/screen-activity/sync", testOwner, payload, http.StatusOK)
	if !bytes.Contains(out, []byte(`"synced":2`)) || !bytes.Contains(out, []byte(`"frame_requests":[]`)) {
		t.Fatalf("unexpected sync: %s", out)
	}
	ref := r.bench.Raw.Doc("users/" + testOwner + "/screen_activity/desktop-1")
	before, err := ref.Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	replay := r.want(t, http.MethodPost, "/v1/screen-activity/sync", testOwner, payload, http.StatusOK)
	after, err := ref.Get(t.Context())
	if err != nil || !bytes.Equal(replay, out) || !before.UpdateTime.Equal(after.UpdateTime) {
		t.Fatalf("sync replay changed the receipt or document: %s %v", replay, err)
	}
	rows := jsonBody[[]screenframes.ActivityRow](t, r.want(t, http.MethodGet, "/v1/screen-activity?date=2026-12-10", testOwner, "", http.StatusOK))
	if len(rows) != 1 || rows[0]["appName"] != "Editor" || rows[0]["captureEligible"] != true {
		t.Fatalf("day listing = %#v", rows)
	}
	r.bench.Mark(t, testOwner, map[string]any{"status": "deleting"})
	call := apitest.CallForTest(t, testOwner)
	err = r.store.WriteActivity(t.Context(), call, map[string]screenframes.ActivityRow{"blocked": {"appName": "Editor"}})
	if err == nil || r.bench.Exists(t, "users/"+testOwner+"/screen_activity/blocked") {
		t.Fatalf("deleting owner write was not fenced: %v", err)
	}
}

func TestEmptyScreenshotDeletionWithoutBucket(t *testing.T) {
	t.Parallel()
	r := makeRig(t)
	r.seed(t, "users/"+testOwner+"/conversations/note", map[string]any{"id": "note"})
	call := apitest.CallForTest(t, testOwner)
	objects, set, err := r.store.DeleteFrames(t.Context(), call, "note", "", "")
	if err != nil || len(objects) != 0 || set.Revision != 0 {
		t.Fatalf("empty deletion: %+v %v", set, err)
	}
	if _, _, err := r.store.DeleteFrames(t.Context(), call, "note", "absent", ""); !errors.Is(err, screenframes.ErrFrameMissing) {
		t.Fatalf("missing frame: %v", err)
	}
}

func TestTombstoneBlocksStaleScreenshotAndPhotoMetadata(t *testing.T) {
	t.Parallel()
	r := makeRig(t)
	root := "users/" + testOwner + "/"
	conv := root + "conversations/note"
	r.seed(t, conv, map[string]any{"id": "note", "visibility": "shared", "screenshot_sharing_enabled": true})
	r.seed(t, conv+"/screen_frames/one", map[string]any{"id": "one", "role": "banner", "captured_at": r.store.Clock.Now(), "storage_bucket": testBucket})
	r.seed(t, conv+"/photos/p", map[string]any{"id": "p", "storage_id": "permanent-p"})
	r.seed(t, root+"deleted_conversations/note", map[string]any{"conversation_id": "note"})
	const base = "/v1/conversations/note/"
	r.want(t, "GET", base+"screenshots", testOwner, "", 404)
	r.want(t, "DELETE", base+"screenshots/one", testOwner, "", 404)
	r.want(t, "DELETE", base+"screenshots", testOwner, "", 404)
	r.want(t, "PATCH", base+"screenshot-sharing", testOwner, `{"enabled":false}`, 404)
	if _, _, err := r.store.Photo(t.Context(), apitest.CallForTest(t, testOwner), "note", "p"); !errors.Is(err, screenframes.ErrMissing) {
		t.Fatalf("photo lookup: %v", err)
	}
	out := r.want(t, "GET", base+"shared/screenshots", "", "", 200)
	if !bytes.Contains(out, []byte(`"banner":null`)) || !r.bench.Exists(t, conv+"/screen_frames/one") {
		t.Fatalf("unexpected tombstone response or deletion: %s", out)
	}
}

func TestScreenshotSettingsAndSharedAudienceGateSigning(t *testing.T) {
	t.Parallel()
	r := makeRig(t)
	conv := "users/" + testOwner + "/conversations/note"
	r.seed(t, "users/"+testOwner, map[string]any{"meeting_note_screenshots_enabled": true})
	r.seed(t, conv, map[string]any{"id": "note", "owner_uid": testOwner, "visibility": "shared"})
	r.seed(t, conv+"/screen_frames/frame-one", map[string]any{
		"id": "frame-one", "role": "banner", "captured_at": r.store.Clock.Now(), "storage_bucket": testBucket,
	})
	const shared = "/v1/conversations/note/shared/screenshots"
	out := r.want(t, http.MethodGet, shared, "", "", http.StatusOK)
	if !strings.Contains(string(out), "https://screenshots.invalid/") {
		t.Fatalf("shared screenshot missing: %s", out)
	}
	r.want(t, http.MethodPatch, "/v1/screen-frame-egress/settings", testOwner,
		`{"meeting_note_screenshots_enabled":false}`, http.StatusOK)
	out = r.want(t, http.MethodGet, shared, "", "", http.StatusOK)
	if !bytes.Contains(out, []byte(`"banner":null`)) {
		t.Fatalf("screenshot setting did not hide the banner: %s", out)
	}
	r.want(t, http.MethodDelete, "/v1/conversations/note/screenshots/frame-one", testOwner, "", http.StatusOK)
	if r.bench.Exists(t, conv+"/screen_frames/frame-one") {
		t.Fatal("deleted frame remains in Firestore")
	}
}

func TestFrameCustodyDoesNotRepeatFirestoreWrites(t *testing.T) {
	r := makeRig(t)
	r.seed(t, "users/"+testOwner+"/conversations/note", map[string]any{"id": "note"})
	row := createFrame(t, r)
	r.want(t, http.MethodPost, "/v1/frame-requests/"+row.ID+"/state", testOwner,
		`{"device_id":"desktop","state":"claimed"}`, http.StatusOK)

	// The SDK's implicit emulator connection bypasses the accounting interceptor.
	host := os.Getenv(docstoretest.HostEnv)
	t.Setenv(docstoretest.HostEnv, "")
	project := strings.Split(r.bench.Raw.Doc("users/"+testOwner).Path, "/")[1]
	var receiptWrites, conversationWrites atomic.Int64
	store, err := docstore.Open(t.Context(), docstore.Config{Project: project, Emulator: host}, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    func(string, string, string, int) {},
		Write: func(collection, op, _ string) {
			if collection == "other" && op == "set" {
				receiptWrites.Add(1)
			}
			if collection == "users/conversations" && op == "update" {
				conversationWrites.Add(1)
			}
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := store.Close(); err != nil {
			t.Error(err)
		}
	})

	adapter := Store{Docs: store, Clock: r.store.Clock}
	call := apitest.CallForTest(t, testOwner)
	device := screenframes.Device{ID: "desktop"}
	const temporary = "temporary-fixture"
	if err := adapter.ReserveUpload(t.Context(), call, row.ID, device, temporary, 77); err != nil {
		t.Fatal(err)
	}
	if got := receiptWrites.Load(); got != 1 {
		t.Fatalf("upload reservation committed %d receipt writes, want 1", got)
	}
	if _, err := adapter.CommitUpload(t.Context(), call, row.ID, device, temporary, 77); err != nil {
		t.Fatal(err)
	}
	promotion := screenframes.Promotion{Device: device, Conversation: "note"}
	if _, err := adapter.ReservePromotion(t.Context(), call, row.ID, promotion); err != nil {
		t.Fatal(err)
	}
	if _, err := adapter.Attach(t.Context(), call, row.ID, promotion, permanentKey(row.ID)); err != nil {
		t.Fatal(err)
	}
	if got := conversationWrites.Load(); got != 1 {
		t.Fatalf("promotion committed %d conversation updates, want 1", got)
	}
}

func TestActivityListPreservesDesktopFields(t *testing.T) {
	t.Parallel()
	r := makeRig(t)
	r.seed(t, "users/"+testOwner+"/screen_activity/desktop-1", map[string]any{
		"timestamp": "2026-12-11 00:00:00.000", "displayName": "External",
	})
	out := r.want(t, http.MethodGet, "/v1/screen-activity", testOwner, "", http.StatusOK)
	rows := jsonBody[[]screenframes.ActivityRow](t, out)
	if len(rows) != 1 || rows[0]["displayName"] != "External" {
		t.Fatalf("missing extra desktop field: %s", out)
	}
}

func TestDedupeUsesOriginalTargetBeforeNormalization(t *testing.T) {
	t.Parallel()
	r := makeRig(t)
	create := func(payload string) screenframes.Envelope {
		return jsonBody[screenframes.Envelope](t, r.want(t, http.MethodPost, "/v1/frame-requests", testOwner, payload, http.StatusOK))
	}
	first := create(`{"device_id":"desktop","dedupe_key":"key","screenshot_id":" 1 "}`)
	second := create(`{"device_id":"desktop","dedupe_key":"key","screenshot_id":"1"}`)
	if first.Request.Screenshot == nil || *first.Request.Screenshot != "1" || second.Deduplicated || first.Request.ID == second.Request.ID {
		t.Fatal("target normalization changed the queue identity")
	}
}

func TestStatusUsesDocumentIDWhenFieldMissing(t *testing.T) {
	r := makeRig(t)
	stamp := time.Date(2026, 1, 1, 12, 0, 0, 0, time.UTC)
	r.seed(t, "users/"+testOwner+"/frame_requests/local", map[string]any{"uid": testOwner, "device_id": "local", "dedupe_key": "local", "created_at": stamp, "expires_at": stamp.Add(time.Minute)})
	out := jsonBody[screenframes.Envelope](t, r.want(t, "GET", "/v1/frame-requests/status/local", testOwner, "", 200))
	if out.Request.ID != "local" {
		t.Fatalf("request id %q", out.Request.ID)
	}
	live := map[string]any{"uid": testOwner, "device_id": "local", "account_generation": int64(0), "dedupe_key": "x", "state": "requested", "created_at": r.store.Clock.Now(), "expires_at": r.store.Clock.Now().Add(time.Minute)}
	r.seed(t, "users/"+testOwner+"/frame_requests/legacy", live)
	batch := jsonBody[struct {
		Requests []screenframes.FrameRequest `json:"requests"`
	}](t, r.want(t, "GET", "/v1/frame-requests/pending?device_id=local", testOwner, "", 200))
	if len(batch.Requests) != 1 || batch.Requests[0].ID != "legacy" {
		t.Fatalf("pending: %+v", batch)
	}
	r.want(t, "POST", "/v1/frame-requests/legacy/state", testOwner, `{"device_id":"local","state":"claimed"}`, 200)
}

func TestDeleteFramesWithoutConfiguredBucketDeletesAndStagesCleanup(t *testing.T) {
	t.Parallel()
	r := makeRig(t)
	r.seed(t, "users/"+testOwner+"/conversations/note", map[string]any{"id": "note"})
	r.seed(t, "users/"+testOwner+"/conversations/note/screen_frames/f1", map[string]any{
		"storage_bucket": "legacy-bucket", "captured_at": r.store.Clock.Now(),
	})
	objects, set, err := r.store.DeleteFrames(t.Context(), apitest.CallForTest(t, testOwner), "note", "", "")
	if err != nil || len(objects) != 0 || set.Revision != 0 || len(set.Frames) != 0 {
		t.Fatalf("empty-bucket delete: objects=%+v set=%+v err=%v", objects, set, err)
	}
	snap, getErr := r.bench.Raw.Doc("users/" + testOwner + "/conversations/note/screen_frames/f1").Get(t.Context())
	if getErr == nil && snap.Exists() {
		t.Fatal("frame document should be deleted")
	}
}
