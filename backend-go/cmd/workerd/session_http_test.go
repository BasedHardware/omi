package main

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"slices"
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

func TestExternalSessionCustodyFailuresKeepWireDispositions(t *testing.T) {
	audio := silentSessionWAV()
	const uid = "owner"
	keys := []session.IdempotencyKey{session.Key(uid, 100, sha256.Sum256(audio))}
	body, err := json.Marshal(sessionAdmissionWire{
		Version: 1, Files: 1, Lane: "fresh", ContentID: string(keys[0]), Keys: keys,
		Chunks: []sessionAudioWire{{Bytes: audio, Capture: 100, Route: session.GPU, Meta: session.Metadata{EngineEpoch: 1}}},
	})
	if err != nil {
		t.Fatal(err)
	}
	for _, test := range []struct {
		err    error
		status int
		reason []string
		tag    string
	}{
		{sessionstore.ErrEpochSealed, http.StatusServiceUnavailable, []string{"epoch_sealed"}, "epoch_sealed"},
		{sessionstore.ErrReceiptConflict, http.StatusUnprocessableEntity, []string{"receipt_conflict"}, "receipt_conflict"},
		{session.ErrInvalid, http.StatusUnprocessableEntity, nil, "invalid_input"},
		{queue.ErrErased, http.StatusGone, nil, "privacy"},
		{session.ErrDeleted, http.StatusGone, nil, "deleted"},
		{session.ErrExpired, http.StatusUnauthorized, nil, "expired"},
		{errors.New("private detail"), http.StatusServiceUnavailable, nil, "store"},
	} {
		var reasons []string
		edge := sessionHTTP{
			admitUpload:    func(context.Context, string, []sessionprivacy.Capture, float64, func() error) error { return test.err },
			observeCustody: func(reason string) { reasons = append(reasons, reason) },
		}
		response := httptest.NewRecorder()
		edge.admit(response, httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, bytes.NewReader(body)),
			sessionOwnerProof{uid: uid})
		if tag := response.Header().Get("X-Omi-Session-Rejection"); tag != test.tag {
			t.Errorf("rejection tag = %q, want %q", tag, test.tag)
		}
		if response.Code != test.status || !slices.Equal(reasons, test.reason) {
			t.Errorf("admission with %v = status %d reasons %v, want %d %v", test.err, response.Code, reasons, test.status, test.reason)
		}
	}
}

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
	request = httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil)
	request.Header.Set("X-Omi-Session-Owner", proof(http.MethodGet, path, subject+":125:byok"))
	if got := s.owner(request).uid; got != "" {
		t.Fatal("funding claim accepted outside admission")
	}
	enabled := s
	enabled.byok = true
	for _, tc := range []struct {
		edge    sessionHTTP
		claim   string
		status  int
		funding session.Funding
	}{
		{s, ":125:byok", http.StatusForbidden, ""},
		{enabled, ":125:byok", http.StatusNoContent, session.BYOKFunded},
		{enabled, ":125:platform", http.StatusNoContent, session.PlatformFunded},
		{s, ":125:platform", http.StatusNoContent, session.PlatformFunded},
		{enabled, ":125", http.StatusUnauthorized, ""},
		{enabled, ":125:", http.StatusUnauthorized, ""},
		{enabled, ":125:BYOK", http.StatusUnauthorized, ""},
		{enabled, ":125:byok:platform", http.StatusUnauthorized, ""},
		{enabled, ":125:already_paid", http.StatusUnauthorized, ""},
	} {
		req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, nil)
		req.Header.Set("X-Omi-Session-Owner", proof(http.MethodPost, req.URL.Path, subject+tc.claim))
		response := httptest.NewRecorder()
		var funded session.Funding
		tc.edge.authFunded(func(w http.ResponseWriter, _ *http.Request, proof sessionOwnerProof) {
			funded = proof.funding
			w.WriteHeader(http.StatusNoContent)
		})(response, req)
		if response.Code != tc.status || funded != tc.funding {
			t.Errorf("%q byok=%t admission = %d %q, want %d %q", tc.claim, tc.edge.byok, response.Code, funded, tc.status, tc.funding)
		}
	}
	// A BYOK proof signed for one owner cannot be replayed as another owner's.
	request = httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, nil)
	signed := proof(http.MethodPost, sessionAdmissionPath, subject+":125:byok")
	other := base64.RawURLEncoding.EncodeToString([]byte("other"))
	request.Header.Set("X-Omi-Session-Owner", other+signed[len(subject):])
	if got := enabled.owner(request); got.uid != "" || got.funding != "" {
		t.Fatalf("re-addressed BYOK proof accepted: %+v", got)
	}
}

func TestSessionBYOKKillSwitchParsesClosedValues(t *testing.T) {
	for value, want := range map[string]bool{"": true, "on": true, "off": false} {
		got, err := sessionBYOK(func(string) (string, bool) { return value, value != "" })
		if err != nil || got != want {
			t.Errorf("GO_BATCH_SESSION_BYOK=%q = %t, %v; want %t", value, got, err, want)
		}
	}
	for _, value := range []string{"true", "1", "ON", "yes"} {
		if _, err := sessionBYOK(func(string) (string, bool) { return value, true }); err == nil {
			t.Errorf("GO_BATCH_SESSION_BYOK=%q accepted", value)
		}
	}
}

func TestSessionUnitCarriesAdmissionFunding(t *testing.T) {
	key := batch.UnitKey{OwnerID: "owner", Epoch: 1, SegmentID: "segment"}
	for funding, want := range map[session.Funding]rules.Funding{
		session.PlatformFunded: rules.Platform, session.BYOKFunded: rules.BYOK,
	} {
		unit := sessionUnit(session.Chunk{CaptureEnd: 1}, key, session.Metadata{Funding: funding})
		if unit.Funding != want || !unit.RequiresAdmission {
			t.Errorf("funding %q unit = %q admission=%t, want %q", funding, unit.Funding, unit.RequiresAdmission, want)
		}
	}
}

func TestSessionAdmissionStampsFundingFromProofOnly(t *testing.T) {
	ctx := t.Context()
	store, privacy, pool, q := openSessionHTTPTestStores(t)
	edge := sessionHTTP{queue: q, store: store, intake: session.Intake{Queue: q, Store: store}, admitUpload: privacy.Admit, byok: true}
	audio := silentSessionWAV()
	post := func(uid string, capture float64, funding, body session.Funding) *httptest.ResponseRecorder {
		t.Helper()
		raw, err := json.Marshal(sessionAdmissionWire{Version: 1, Files: 1, Lane: "fresh",
			Chunks: []sessionAudioWire{{Bytes: audio, Capture: capture, Route: session.GPU,
				Meta: session.Metadata{EngineEpoch: 1, Funding: body}}}})
		if err != nil {
			t.Fatal(err)
		}
		response := httptest.NewRecorder()
		edge.admit(response, httptest.NewRequestWithContext(ctx, http.MethodPost, sessionAdmissionPath, bytes.NewReader(raw)),
			sessionOwnerProof{uid: uid, funding: funding})
		return response
	}
	// The body is unsigned: it can neither claim nor restate an exemption.
	for _, tc := range []struct{ proof, body session.Funding }{
		{session.PlatformFunded, session.BYOKFunded},
		{session.BYOKFunded, session.BYOKFunded},
		{session.BYOKFunded, "platform"},
	} {
		if response := post("byok-owner", 50, tc.proof, tc.body); response.Code != http.StatusUnprocessableEntity {
			t.Fatalf("proof %q with body funding %q = %d %s", tc.proof, tc.body, response.Code, response.Body)
		}
	}
	funding := func(uid string, capture float64) string {
		t.Helper()
		var got string
		key := session.Key(uid, capture, sha256.Sum256(audio))
		if err := pool.QueryRow(ctx, `SELECT COALESCE(metadata->>'funding','') FROM session_chunks WHERE uid=$1 AND chunk_key=$2`,
			uid, key).Scan(&got); err != nil {
			t.Fatal(err)
		}
		return got
	}
	for _, tc := range []struct {
		uid     string
		funding session.Funding
		want    string
	}{
		{"byok-owner", session.BYOKFunded, "byok"},
		{"platform-owner", session.PlatformFunded, ""},
	} {
		if response := post(tc.uid, 100, tc.funding, ""); response.Code != http.StatusOK {
			t.Fatalf("%s admission = %d %s", tc.uid, response.Code, response.Body)
		}
		if got := funding(tc.uid, 100); got != tc.want {
			t.Fatalf("%s stored funding = %q, want %q", tc.uid, got, tc.want)
		}
	}
	// Admission decides once: a platform retry of a BYOK chunk keeps BYOK.
	if response := post("byok-owner", 100, session.PlatformFunded, ""); response.Code != http.StatusOK {
		t.Fatalf("retry = %d %s", response.Code, response.Body)
	}
	if got := funding("byok-owner", 100); got != "byok" {
		t.Fatalf("retry changed funding to %q", got)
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
		edge.admit(response, httptest.NewRequestWithContext(ctx, http.MethodPost, sessionAdmissionPath, bytes.NewReader(body)), sessionOwnerProof{uid: uid})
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
	if err != nil || result.Failed || result.SpeechDetectedNoText || result.SpeechSeconds != 0 || len(result.Payload) != 0 {
		t.Fatalf("empty recognition settlement: %+v, %v", result, err)
	}
	*receipt.SpeechSeconds = 2
	kept, err := speechResult([]byte(`{"audio_seconds":2,"speech_seconds":2,"words":[]}`), 2, &receipt)
	if err != nil || kept.Failed || !kept.SpeechDetectedNoText || kept.SpeechSeconds != 0 || kept.Payload != nil {
		t.Fatalf("phone retention: %+v, %v", kept, err)
	}
	*receipt.SpeechSeconds = 1.5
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

func TestSessionRejectsIncompleteEvidence(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		outcome rules.Outcome
		raw     string
	}{
		{rules.Silence, `{"audio_seconds":2,"words":[]}`},
		{rules.Silence, `{"audio_seconds":2,"speech_seconds":null,"words":[]}`},
		{rules.Silence, `{"audio_seconds":2,"speech_seconds":0}`},
		{rules.NoRecoverableSpeech, `{"audio_seconds":2,"speech_seconds":1,"words":null}`},
		{rules.Success, `{"audio_seconds":1.95,"speech_seconds":2,"words":[{"word":"hi","timestamp":[0,1]}]}`},
	} {
		if _, err := speechResult([]byte(tc.raw), 2, &batch.ResultReceipt{Outcome: tc.outcome}); !errors.Is(err, session.ErrInvalid) {
			t.Errorf("accepted invalid %s evidence: %s", tc.outcome, tc.raw)
		}
	}
	if _, err := speechResult([]byte(`{"audio_seconds":2,"speech_seconds":0,"words":[]}`), 2, &batch.ResultReceipt{Outcome: rules.Silence}); err != nil {
		t.Fatal(err)
	}
}

// SCA-9064: the owner proof's expiry bounds acceptance, not only the request start.
func TestSessionAdmissionAcceptsOnlyWithinTheProofExpiry(t *testing.T) {
	secret := bytes.Repeat([]byte("k"), 32)
	subject := base64.RawURLEncoding.EncodeToString([]byte("owner"))
	sign := func(encoded string) string {
		mac := hmac.New(sha256.New, secret)
		mac.Write([]byte(http.MethodPost + "\n" + sessionAdmissionPath + "\n" + encoded))
		return encoded + "." + base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
	}
	// The subject format is unchanged: old and new callers send <uid>:<expiry>:<funding>.
	request := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, nil)
	request.Header.Set("X-Omi-Session-Owner", sign(subject+":125:platform"))
	proof := sessionHTTP{secret: secret, clock: clock.Fixed{T: time.Unix(100, 0)}}.owner(request)
	if proof.uid != "owner" || !proof.expires.Equal(time.Unix(125, 0)) {
		t.Fatalf("proof = %+v", proof)
	}

	body, err := json.Marshal(sessionAdmissionWire{Version: 1, Files: 1, Lane: "fresh",
		Chunks: []sessionAudioWire{{Bytes: silentSessionWAV(), Capture: 100, Route: session.GPU, Meta: session.Metadata{EngineEpoch: 1}}}})
	if err != nil {
		t.Fatal(err)
	}
	var outcomes []string
	stored := error(nil)
	admit := func(now, expires time.Time) (int, int, time.Duration) {
		t.Helper()
		calls, limit := 0, time.Duration(0)
		edge := sessionHTTP{clock: clock.Fixed{T: now}, observeIntake: func(o string) { outcomes = append(outcomes, o) },
			admitUpload: func(ctx context.Context, _ string, _ []sessionprivacy.Capture, _ float64, _ func() error) error {
				calls++
				deadline, ok := ctx.Deadline()
				if !ok {
					t.Fatal("admission ran without a deadline")
				}
				limit = time.Until(deadline)
				return stored
			}}
		response := httptest.NewRecorder()
		edge.admit(response, httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, bytes.NewReader(body)),
			sessionOwnerProof{uid: "owner", expires: expires})
		return response.Code, calls, limit
	}
	// The proof expired while the body was sent: refused after decoding, nothing admitted.
	if code, calls, _ := admit(time.Unix(200, 0), time.Unix(200, 0)); code != http.StatusUnauthorized || calls != 0 {
		t.Fatalf("expired proof = %d with %d admissions", code, calls)
	}
	// The store's fence refused the commit: the same answer, counted the same way.
	stored = session.ErrExpired
	if code, _, _ := admit(time.Unix(100, 0), time.Unix(110, 0)); code != http.StatusUnauthorized {
		t.Fatalf("fenced admission = %d", code)
	}
	stored = nil
	if !slices.Equal(outcomes, []string{"expired", "expired"}) {
		t.Fatalf("intake outcomes = %v", outcomes)
	}
	outcomes = nil
	// Admission runs under the proof's remaining life, capped at 25 s.
	for _, tc := range []struct {
		expires  int64
		min, max time.Duration
	}{{110, 9 * time.Second, 10 * time.Second}, {1000, 24 * time.Second, 25 * time.Second}} {
		code, calls, limit := admit(time.Unix(100, 0), time.Unix(tc.expires, 0))
		if code != http.StatusOK || calls != 1 || limit <= tc.min || limit > tc.max {
			t.Fatalf("expires %d: code %d, %d admissions, deadline in %s", tc.expires, code, calls, limit)
		}
	}
}

func TestSessionAdmissionRejectionTags(t *testing.T) {
	edge := sessionHTTP{vendor: make(map[session.Route]sessionVendor)}
	edge.vendor[session.Soniox] = &refusedVendor{}
	for _, tc := range []struct {
		tag    string
		change func(*sessionAudioWire)
	}{
		{"wav", func(c *sessionAudioWire) { c.Bytes = nil }},
		{"route", func(c *sessionAudioWire) { c.Route = "private-route" }},
		{"epoch", func(c *sessionAudioWire) { c.Meta.EngineEpoch = 0 }},
		{"generation", func(c *sessionAudioWire) { c.Meta.PrivacyGeneration = -1 }},
		{"funding", func(c *sessionAudioWire) { c.Meta.Funding = session.BYOKFunded }},
		{"capture", func(c *sessionAudioWire) { c.Capture = 1e11 }},
		{"vendor_spans", func(c *sessionAudioWire) {
			c.Route = session.Soniox
			c.Meta.VendorSpans = []session.SpeechSpan{{End: 0.05}}
		}},
	} {
		chunk := sessionAudioWire{Bytes: silentSessionWAV(), Route: session.GPU, Meta: session.Metadata{EngineEpoch: 1}}
		tc.change(&chunk)
		body, err := json.Marshal(sessionAdmissionWire{Version: 1, Lane: "fresh", Files: 1, Chunks: []sessionAudioWire{chunk}})
		if err != nil {
			t.Fatal(err)
		}
		response := httptest.NewRecorder()
		edge.admit(response, httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, bytes.NewReader(body)), sessionOwnerProof{uid: "owner"})
		if tag := response.Header().Get("X-Omi-Session-Rejection"); response.Code != http.StatusUnprocessableEntity || tag != tc.tag {
			t.Errorf("got %d %q, want 422 %q", response.Code, tag, tc.tag)
		}
	}
}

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
