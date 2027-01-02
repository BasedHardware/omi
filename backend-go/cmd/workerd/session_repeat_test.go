package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// SCA-10803 over the wire: the edge finds the held A+B chunk, then sends B as
// an upload with no audio that covers it. Its receipt follows A+B.
func TestSessionRepeatAdmitsAnUploadOfOnlyHeldAudio(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	store, privacy, pool, q := openSessionHTTPTestStores(t)
	edge := sessionHTTP{queue: q, store: store, intake: session.Intake{Queue: q, Store: store, Objects: &memoryObjects{}},
		admitUpload: privacy.AdmitPrepared}
	proof := sessionOwnerProof{uid: "owner", funding: session.PlatformFunded}
	speech := silentSessionWAV()
	speech[len(speech)-1] = 0xff
	meta := session.Metadata{EngineEpoch: 1, Source: "omi", ClientDeviceID: "phone"}
	held := session.Key("owner", 1000, sha256.Sum256(speech))
	content := func(name string) string { return string(session.Key("owner", 0, sha256.Sum256([]byte(name)))) }
	admit := func(wire sessionAdmissionWire) *httptest.ResponseRecorder {
		t.Helper()
		wire.Version, wire.Files, wire.Lane = 1, 1, "fresh"
		raw, err := json.Marshal(wire)
		if err != nil {
			t.Fatal(err)
		}
		response := httptest.NewRecorder()
		edge.admit(response, httptest.NewRequestWithContext(ctx, http.MethodPost, sessionAdmissionPath, bytes.NewReader(raw)), proof)
		return response
	}
	first := admit(sessionAdmissionWire{ContentID: content("A+B"), Keys: []session.IdempotencyKey{held},
		Chunks: []sessionAudioWire{{Bytes: speech, Capture: 1000, Route: session.GPU, Meta: meta}}})
	if first.Code != http.StatusOK {
		t.Fatalf("A+B = %d %s", first.Code, first.Body)
	}
	// Only transcribed audio can be covered.
	if _, err := pool.Exec(ctx, `UPDATE session_chunks SET state='complete',settled_at=clock_timestamp()`); err != nil {
		t.Fatal(err)
	}

	body, err := json.Marshal(map[string]any{"epoch": 1, "privacy_generation": 0, "source": "omi", "client_device_id": "phone",
		"is_locked": false, "capture_start": 999.5, "capture_end": 1001, "content_id": content("B")})
	if err != nil {
		t.Fatal(err)
	}
	listed := httptest.NewRecorder()
	edge.repeats(listed, httptest.NewRequestWithContext(ctx, http.MethodPost, sessionRepeatsPath, bytes.NewReader(body)), "owner")
	var reply struct {
		Version int `json:"version"`
		Chunks  []struct {
			Key   session.IdempotencyKey `json:"key"`
			Audio string                 `json:"audio_uri"`
		} `json:"chunks"`
	}
	if listed.Code != http.StatusOK || json.Unmarshal(listed.Body.Bytes(), &reply) != nil || reply.Version != 1 ||
		len(reply.Chunks) != 1 || reply.Chunks[0].Key != held || reply.Chunks[0].Audio == "" {
		t.Fatalf("repeats = %d %s", listed.Code, listed.Body)
	}

	covered := []session.IdempotencyKey{held}
	for name, wire := range map[string]sessionAdmissionWire{
		"no audio and nothing covered": {ContentID: content("B"), Keys: covered, Epoch: 1},
		"covered outside the manifest": {ContentID: content("B"), Covered: covered, Epoch: 1,
			Keys: []session.IdempotencyKey{session.Key("owner", 5, sha256.Sum256([]byte("other")))}},
		"covered without an epoch": {ContentID: content("B"), Keys: covered, Covered: covered},
		"covered without content":  {Keys: covered, Covered: covered, Epoch: 1},
	} {
		if response := admit(wire); response.Code != http.StatusUnprocessableEntity {
			t.Fatalf("%s = %d %s", name, response.Code, response.Body)
		}
	}
	missing := session.Key("owner", 1000, sha256.Sum256([]byte("not held")))
	if response := admit(sessionAdmissionWire{ContentID: content("C"), Keys: []session.IdempotencyKey{missing},
		Covered: []session.IdempotencyKey{missing}, Epoch: 1}); response.Code != http.StatusUnprocessableEntity ||
		response.Header().Get("X-Omi-Session-Rejection-Detail") != "covered_changed" {
		t.Fatalf("covering audio Go does not hold = %d %v", response.Code, response.Header())
	}

	if !bytes.Contains(listed.Body.Bytes(), []byte(`"receipt":null`)) {
		t.Fatalf("a first attempt has no receipt: %s", listed.Body)
	}

	for range 2 { // the exact retry returns the same receipt
		repeat := admit(sessionAdmissionWire{ContentID: content("B"), Keys: covered, Covered: covered, Epoch: 1})
		var receipt map[string]any
		if repeat.Code != http.StatusOK || json.Unmarshal(repeat.Body.Bytes(), &receipt) != nil ||
			receipt["upload_id"] != session.UploadHandle(covered) || receipt["disposition"] != "cache_hit" {
			t.Fatalf("B = %d %s", repeat.Code, repeat.Body)
		}
	}
	// From then on the upload is offered its own receipt and nothing else.
	own := httptest.NewRecorder()
	edge.repeats(own, httptest.NewRequestWithContext(ctx, http.MethodPost, sessionRepeatsPath, bytes.NewReader(body)), "owner")
	var anonymous map[string]any
	if err = json.Unmarshal(body, &anonymous); err != nil {
		t.Fatal(err)
	}
	anonymous["client_device_id"] = "" // A retry that lost its device header still finds its receipt.
	bare, err := json.Marshal(anonymous)
	if err != nil {
		t.Fatal(err)
	}
	lost := httptest.NewRecorder()
	edge.repeats(lost, httptest.NewRequestWithContext(ctx, http.MethodPost, sessionRepeatsPath, bytes.NewReader(bare)), "owner")
	if lost.Code != http.StatusOK || lost.Body.String() != own.Body.String() {
		t.Fatalf("receipt without a device = %d %s", lost.Code, lost.Body)
	}
	var again struct {
		Chunks  []any                       `json:"chunks"`
		Receipt *sessionstore.RepeatReceipt `json:"receipt"`
	}
	if own.Code != http.StatusOK || json.Unmarshal(own.Body.Bytes(), &again) != nil || again.Chunks == nil || len(again.Chunks) != 0 ||
		again.Receipt == nil || !again.Receipt.Committed || len(again.Receipt.Chunks) != 1 ||
		again.Receipt.Chunks[0].Key != held || !again.Receipt.Chunks[0].Complete || *again.Receipt.Chunks[0].Start != 1000 {
		t.Fatalf("own receipt = %d %s", own.Code, own.Body)
	}
	var chunks, receipts int
	if err := pool.QueryRow(ctx, `SELECT (SELECT count(*) FROM session_chunks),
		(SELECT count(*) FROM session_external_receipts WHERE committed)`).Scan(&chunks, &receipts); err != nil {
		t.Fatal(err)
	}
	if chunks != 1 || receipts != 2 {
		t.Fatalf("chunks=%d receipts=%d", chunks, receipts)
	}
}
