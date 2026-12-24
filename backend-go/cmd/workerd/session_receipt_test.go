package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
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

func TestDeletedVendorReceiptStopsReplay(t *testing.T) {
	f := newHandoverFixture(t)
	f.gpu.store.SecondTranscriber = false
	f.admit()
	f.failGPU(new(6.0))
	f.gpu.store.SecondTranscriber = true
	uid, key, handle := "owner", handoverKey(), handoverKey().UploadID()
	f.exec("UPDATE session_chunks SET upload_ids=ARRAY['" + handle + "']")
	if _, err := f.pool.Exec(t.Context(), `INSERT INTO session_external_receipts(uid,content_id,epoch,handle,keys,committed)
 VALUES($1,$2,1,$3,ARRAY[$2::text],true)`, uid, string(key), handle); err != nil {
		t.Fatal(err)
	}
	sid := f.want(session.Failed, session.GPU).SessionID
	if _, err := f.db.Raw.Doc("users/owner/deleted_conversations/"+sid).Set(t.Context(), map[string]any{"deleted": true}); err != nil {
		t.Fatal(err)
	}
	edge := sessionHTTP{queue: f.gpu.queue, store: f.gpu.store, admitUpload: f.privacy.Admit}
	wire, err := json.Marshal(map[string]any{"content_id": key, "epoch": 1})
	if err != nil {
		t.Fatal(err)
	}
	probe := func() {
		t.Helper()
		responses := make(chan int, 4)
		for range 2 {
			go func() {
				resp := httptest.NewRecorder()
				edge.receipt(resp, httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/internal/batch/session-receipt", bytes.NewReader(wire)), uid)
				responses <- resp.Code
				req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/internal/batch/session-status/"+handle, nil)
				req.SetPathValue("handle", handle)
				req.Header.Set("X-Omi-Session-Replay", "1")
				resp = httptest.NewRecorder()
				edge.status(resp, req, uid)
				responses <- resp.Code
			}()
		}
		for range 4 {
			if code := <-responses; code != http.StatusConflict {
				t.Errorf("deleted replay: %d", code)
			}
		}
	}
	for _, want := range []string{"failed", "partial_failure"} {
		if want == "partial_failure" {
			f.exec(`INSERT INTO session_chunks(uid,chunk_key,capture_start_s,capture_end_s,state,upload_ids)
     SELECT uid,'sibling',capture_end_s,capture_end_s+1,'silent',upload_ids FROM session_chunks`)
		}
		f.tenant(func(a queue.Admitting) error {
			st, e := f.gpu.store.Status(t.Context(), a, handle)
			if e == nil && st.Status != want {
				t.Fatalf("status %s, want %s", st.Status, want)
			}
			return e
		})
		probe()
	}
	if err := f.privacy.EnqueueConversation(t.Context(), uid, sid); err != nil {
		t.Fatal(err)
	}
	probe()
	f.exec("UPDATE session_external_receipts SET cancelled=true,purged_count=1")
	f.exec("UPDATE session_chunks SET upload_ids='{}'")
	probe()
}
