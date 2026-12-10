package main

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSessionOwnerProofBindsMethodAndPath(t *testing.T) {
	secret := []byte("synthetic-edge-key-at-least-32-bytes")
	s := sessionHTTP{secret: secret, clock: clock.Fixed{T: time.Unix(100, 0)}}
	path := sessionStatusPath + "bp_go_example"
	proof := func(method, path, subject string) string {
		mac := hmac.New(sha256.New, secret)
		mac.Write([]byte(method + "\n" + path + "\n" + subject))
		return subject + "." + base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
	}
	subject := base64.RawURLEncoding.EncodeToString([]byte("owner"))
	request := httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil)
	request.Header.Set("X-Omi-Session-Owner", proof(http.MethodGet, path, subject+":125"))
	if got := s.owner(request).uid; got != "owner" {
		t.Fatal(got)
	}
	request.URL.Path += "-different"
	if got := s.owner(request).uid; got != "" {
		t.Fatal("proof reused on a different handle")
	}
	request.URL.Path = path
	request.Header.Set("X-Omi-Session-Owner", proof(http.MethodGet, path, subject+":99"))
	if got := s.owner(request).uid; got != "" {
		t.Fatal("expired proof accepted")
	}
	for _, tc := range []struct {
		claim  string
		status int
	}{
		{":125:byok", http.StatusForbidden},
		{":125", http.StatusUnauthorized},
		{":125:platform", http.StatusNoContent},
	} {
		request := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, nil)
		request.Header.Set("X-Omi-Session-Owner", proof(http.MethodPost, request.URL.Path, subject+tc.claim))
		response := httptest.NewRecorder()
		s.auth(func(w http.ResponseWriter, _ *http.Request, _ string) {
			w.WriteHeader(http.StatusNoContent)
		})(response, request)
		if response.Code != tc.status {
			t.Errorf("%q admission status = %d, want %d", tc.claim, response.Code, tc.status)
		}
	}
}

func TestSessionVADRecordsQuietPCMAndKeepsSpeech(t *testing.T) {
	wav := silentSessionWAV()
	duration, quiet, err := inspectSessionWAV(wav)
	if duration != 2.0/16000 || !quiet || err != nil {
		t.Fatalf("quiet PCM: %v %v %v", duration, quiet, err)
	}
	wav[len(wav)-1] = 0xff
	if _, quiet, err := inspectSessionWAV(wav); quiet || err != nil {
		t.Fatalf("speech PCM: %v %v", quiet, err)
	}
	if _, _, err := inspectSessionWAV(wav[:len(wav)-1]); err == nil {
		t.Fatal("truncated audio accepted")
	}
}

func silentSessionWAV() []byte {
	var wav bytes.Buffer
	wav.WriteString("RIFF")
	put := func(n uint32) { wav.Write(binary.LittleEndian.AppendUint32(nil, n)) }
	put(36 + 4)
	wav.WriteString("WAVEfmt ")
	put(16)
	put(0x00010001)
	put(16000)
	put(32000)
	put(0x00100002)
	wav.WriteString("data")
	put(4)
	put(0)
	return wav.Bytes()
}

func openSessionHTTPTestStores(t *testing.T) (*sessionstore.Store, sessionprivacy.Store, *pgxpool.Pool, *queue.Store) {
	t.Helper()
	ctx := t.Context()
	h := queuetest.Open(t, queuetest.Policy())
	pool, err := pgxpool.New(ctx, h.URL)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	store := sessionstore.New(pool, h.Store)
	if err := store.Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	privacy := sessionprivacy.New(pool)
	if err := privacy.Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	return store, privacy, pool, h.Store
}

func TestSessionAdmissionAppendsToOneHandleAcrossRequests(t *testing.T) {
	ctx := t.Context()
	store, privacy, _, q := openSessionHTTPTestStores(t)
	edge := sessionHTTP{queue: q, store: store, intake: session.Intake{Queue: q, Store: store}, admitUpload: privacy.Admit}
	const uid = "owner"
	audio := silentSessionWAV()
	manifest := []session.IdempotencyKey{
		session.Key(uid, 100, sha256.Sum256(audio)),
		session.Key(uid, 3700, sha256.Sum256(audio)),
	}
	post := func(capture float64) *httptest.ResponseRecorder {
		t.Helper()
		body, err := json.Marshal(sessionAdmissionWire{Version: 1, Files: 1, Lane: "backfill", Keys: manifest,
			Chunks: []sessionAudioWire{{Bytes: audio, Capture: capture, Route: session.GPU, Meta: session.Metadata{EngineEpoch: 1}}}})
		if err != nil {
			t.Fatal(err)
		}
		response := httptest.NewRecorder()
		edge.admit(response, httptest.NewRequestWithContext(ctx, http.MethodPost, sessionAdmissionPath, bytes.NewReader(body)), uid)
		return response
	}
	if response := post(3800); response.Code != http.StatusUnprocessableEntity {
		t.Fatalf("admission of unlisted chunk = %d %s", response.Code, response.Body)
	}
	var handle string
	for i, capture := range []float64{100, 3700, 100} {
		response := post(capture)
		var receipt struct {
			Handle      string `json:"upload_id"`
			Disposition string `json:"disposition"`
		}
		if response.Code != http.StatusOK || json.Unmarshal(response.Body.Bytes(), &receipt) != nil {
			t.Fatalf("admission %d = %d %s", i, response.Code, response.Body)
		}
		if i == 0 {
			handle = receipt.Handle
		}
		want := "accepted"
		if i == 2 {
			want = "cache_hit"
		}
		if handle == "" || receipt.Handle != handle || receipt.Disposition != want {
			t.Fatalf("admission %d = %+v, want %s / %s", i, receipt, handle, want)
		}
	}
	resp := httptest.NewRecorder()
	req := httptest.NewRequestWithContext(ctx, http.MethodGet, sessionStatusPath+handle, nil)
	req.SetPathValue("handle", handle)
	edge.status(resp, req, uid)
	var status sessionstore.UploadStatus
	if resp.Code != http.StatusOK || json.Unmarshal(resp.Body.Bytes(), &status) != nil ||
		status.Total != 2 || status.Processed != 2 || status.Files != 1 || status.Status != "completed" {
		t.Fatalf("upload status = %d %s", resp.Code, resp.Body)
	}
}

func TestSessionSettlesPositiveVADWithoutRecoverableWords(t *testing.T) {
	raw := []byte(`{"audio_seconds":2,"speech_seconds":1.5,"words":[]}`)
	receipt := batch.ResultReceipt{Outcome: rules.NoRecoverableSpeech, SpeechSeconds: new(1.5)}
	result, err := speechResult(raw, 2, &receipt)
	if err != nil || !result.Failed || result.SpeechSeconds != 0 || len(result.Payload) != 0 {
		t.Fatalf("empty recognition settlement: %+v, %v", result, err)
	}
	receipt.Outcome = rules.Silence
	if _, err := speechResult(raw, 2, &receipt); !errors.Is(err, session.ErrInvalid) {
		t.Fatalf("positive VAD accepted as silence: %v", err)
	}
	receipt.Outcome = rules.NoRecoverableSpeech
	*receipt.SpeechSeconds = 1
	if _, err := speechResult(raw, 2, &receipt); !errors.Is(err, session.ErrInvalid) {
		t.Fatalf("mismatched worker speech accepted: %v", err)
	}
}
