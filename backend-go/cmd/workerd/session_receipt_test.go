package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestCommittedUploadReceiptBeforeDecode(t *testing.T) {
	store, privacy, _, q := openSessionHTTPTestStores(t)
	edge := sessionHTTP{queue: q, store: store, intake: session.Intake{Queue: q, Store: store}, admitUpload: privacy.AdmitPrepared}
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
	edge := sessionHTTP{queue: f.gpu.queue, store: f.gpu.store, admitUpload: f.privacy.AdmitPrepared}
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

func TestReplayKeepsSurvivingSession(t *testing.T) {
	f := newHandoverFixture(t)
	objects := &restagedObjects{}
	edge := sessionHTTP{queue: f.gpu.queue, store: f.gpu.store, admitUpload: f.privacy.AdmitPrepared,
		intake: session.Intake{Queue: f.gpu.queue, Store: f.gpu.store, Objects: objects}}
	const uid = "owner"
	audio := speechSessionWAV(1)
	wire := sessionAdmissionWire{Version: 1, Files: 1, Lane: "fresh", ContentID: string(handoverKey())}
	for _, start := range []float64{handoverKeyStart, handoverKeyStart + 3600} {
		wire.Keys = append(wire.Keys, session.Key(uid, start, sha256.Sum256(audio)))
		wire.Chunks = append(wire.Chunks, sessionAudioWire{Bytes: audio, Capture: start, Route: session.GPU, Meta: session.Metadata{EngineEpoch: 1}})
	}
	handle := session.UploadHandle(wire.Keys)
	post := func(want int, disposition string) {
		t.Helper()
		body, err := json.Marshal(wire)
		if err != nil {
			t.Fatal(err)
		}
		w := httptest.NewRecorder()
		edge.admit(w, httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, bytes.NewReader(body)), sessionOwnerProof{uid: uid})
		var response struct {
			Disposition string `json:"disposition"`
		}
		if w.Code != want || want == 200 && (json.Unmarshal(w.Body.Bytes(), &response) != nil || response.Disposition != disposition) {
			t.Fatalf("admission %d %s", w.Code, w.Body)
		}
	}
	post(200, "accepted")
	f.exec("UPDATE session_chunks SET state='failed',object_uri=NULL,object_generation=NULL")
	lookup := func(i int) session.Chunk {
		t.Helper()
		var c session.Chunk
		f.tenant(func(a queue.Admitting) error {
			var err error
			c, err = f.gpu.store.Lookup(t.Context(), a, wire.Keys[i])
			return err
		})
		return c
	}
	a, b := lookup(0), lookup(1)
	if a.SessionID == b.SessionID {
		t.Fatal("expected two conversations")
	}
	mark := func(id string) {
		t.Helper()
		if _, err := f.db.Raw.Doc("users/owner/deleted_conversations/"+id).Set(t.Context(), map[string]any{"deleted": true}); err != nil {
			t.Fatal(err)
		}
	}
	probe := func(want int) {
		t.Helper()
		body, err := json.Marshal(map[string]any{"content_id": wire.ContentID, "epoch": 1})
		if err != nil {
			t.Fatal(err)
		}
		w := httptest.NewRecorder()
		edge.receipt(w, httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/internal/batch/session-receipt", bytes.NewReader(body)), uid)
		req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, sessionStatusPath+handle, nil)
		req.SetPathValue("handle", handle)
		req.Header.Set("X-Omi-Session-Replay", "1")
		status := httptest.NewRecorder()
		edge.status(status, req, uid)
		if w.Code != want || status.Code != want {
			t.Fatalf("receipt/status = %d/%d want %d", w.Code, status.Code, want)
		}
	}
	mark(a.SessionID)
	probe(200)
	f.tenant(func(live queue.Admitting) error {
		if err := f.gpu.store.CheckVendorDeletion(t.Context(), live, a.Key, ""); !errors.Is(err, session.ErrDeleted) {
			t.Fatalf("deleted chunk: %v", err)
		}
		return f.gpu.store.CheckVendorDeletion(t.Context(), live, b.Key, "")
	})
	// Run the real purge. It drops this chunk and cancels the bundle receipt.
	if err := f.privacy.EnqueueConversation(t.Context(), uid, a.SessionID); err != nil {
		t.Fatal(err)
	}
	// Queued but not purged yet: the row is still there and must not be restaged.
	all := wire.Chunks
	wire.Chunks = all[:1]
	post(200, "cache_hit")
	if objects.staged != 2 {
		t.Fatalf("a chunk waiting for its purge was staged again: %d", objects.staged)
	}
	for range 4 {
		f.exec("UPDATE session_privacy_purges SET retry_at=now()")
		if _, err := f.privacy.Purge(t.Context(), sessionprivacy.Eraser{Begin: noHold,
			Remove: func(context.Context, string, string) error { return nil }}); err != nil {
			t.Fatal(err)
		}
	}
	rows := func() (purged, bound int, cancelled bool) {
		t.Helper()
		if err := f.pool.QueryRow(t.Context(), `SELECT count(*) FILTER(WHERE chunk_key=$1),count(*) FILTER(WHERE $2=ANY(upload_ids)),
 (SELECT bool_and(cancelled) FROM session_external_receipts) FROM session_chunks`, a.Key, handle).Scan(&purged, &bound, &cancelled); err != nil {
			t.Fatal(err)
		}
		return
	}
	purged, bound, cancelled := rows()
	if bound != 1 || !cancelled {
		t.Fatalf("after purge: deleted chunk rows %d, bound rows %d, cancelled %t", purged, bound, cancelled)
	}
	probe(200)
	wire.Chunks = all[1:]
	post(200, "accepted")
	wire.Chunks = all[:1]
	post(200, "cache_hit")
	wire.Chunks = all
	post(200, "cache_hit")
	if again, _, _ := rows(); again != purged || lookup(1).State != session.Pending || objects.staged != 3 {
		t.Fatalf("restaged %d, deleted chunk rows %d, state %s", objects.staged, again, lookup(1).State)
	}
	mark(b.SessionID)
	probe(409)
	f.exec("INSERT INTO session_engine_seals(uid,sealed_through) VALUES ('owner',1)")
	wire.Chunks = all[:1]
	post(503, "")
}

func TestBackfillCloseProofBindsAttempt(t *testing.T) {
	store, _, _, q := openSessionHTTPTestStores(t)
	edge := sessionHTTP{queue: q, store: store}
	const uid = "owner"
	key := session.Key(uid, 100, sha256.Sum256([]byte("one")))
	content := string(session.Key(uid, 101, sha256.Sum256([]byte("other"))))
	handle := key.UploadID()
	req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/", nil)
	req.SetPathValue("content", content)
	req.SetPathValue("handle", handle)
	rec := httptest.NewRecorder()
	edge.closeBackfill(rec, req, uid)
	var reply map[string]any
	if rec.Code != http.StatusOK || json.Unmarshal(rec.Body.Bytes(), &reply) != nil || reply["schema"] != "backfill_close.v1" || reply["content_id"] != content || reply["job_id"] != handle || reply["closed"] != true {
		t.Fatalf("closure not confirmed: %d", rec.Code)
	}
}
