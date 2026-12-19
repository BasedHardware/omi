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

func TestCommittedUploadReceiptBeforeDecode(t *testing.T) {
	store, privacy, _, q := openSessionHTTPTestStores(t)
	edge := sessionHTTP{queue: q, store: store, intake: session.Intake{Queue: q, Store: store}, admitUpload: privacy.Admit}
	const owner = "test-owner"
	audio := silentSessionWAV()
	const capture = 1800000700.0
	key := session.Key(owner, capture, sha256.Sum256(audio))
	content := string(session.Key(owner, capture, sha256.Sum256([]byte("raw"))))
	probe := func(epoch int64, uid string, code int) *sessionstore.UploadStatus {
		t.Helper()
		body, err := json.Marshal(map[string]any{"epoch": epoch, "content_id": content})
		if err != nil {
			t.Fatal(err)
		}
		resp := httptest.NewRecorder()
		edge.receipt(resp, httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/internal/batch/session-receipt", bytes.NewReader(body)), uid)
		var result struct {
			Receipt *sessionstore.UploadStatus `json:"receipt"`
		}
		if resp.Code != code || code == 200 && json.Unmarshal(resp.Body.Bytes(), &result) != nil {
			t.Fatalf("lookup status %d", resp.Code)
		}
		return result.Receipt
	}
	if probe(2, owner, 200) != nil {
		t.Fatal("receipt before commit")
	}
	wire, err := json.Marshal(sessionAdmissionWire{Version: 1, Files: 1, Lane: "backfill", Keys: []session.IdempotencyKey{key}, ContentID: content,
		Chunks: []sessionAudioWire{{Bytes: audio, Capture: capture, Route: session.GPU, Meta: session.Metadata{EngineEpoch: 2}}}})
	if err != nil {
		t.Fatal(err)
	}
	// Lose the admission response, then recover by raw content rather than decoding again.
	resp := httptest.NewRecorder()
	edge.admit(resp, httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, bytes.NewReader(wire)), sessionOwnerProof{uid: owner})
	if resp.Code != 200 {
		t.Fatalf("admission %d", resp.Code)
	}
	got := probe(2, owner, 200)
	if got == nil || got.JobID != "bp_go_"+string(key) || got.Result != nil || probe(3, owner, 200) != nil || probe(2, "other", 200) != nil {
		t.Fatal("receipt crossed binding or missing")
	}
	if _, err = store.SealEpoch(t.Context(), owner, 2); err != nil {
		t.Fatal(err)
	}
	probe(2, owner, 503)
}
