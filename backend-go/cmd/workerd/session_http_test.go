package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"slices"
	"testing"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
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
		{session.ErrOwnerRefused, http.StatusGone, nil, "privacy"},
		{session.ErrPrivacyPending, http.StatusServiceUnavailable, nil, "privacy_pending"},
		{session.ErrDeleted, http.StatusGone, nil, "deleted"},
		{session.ErrExpired, http.StatusUnauthorized, nil, "expired"},
		{errors.New("private detail"), http.StatusServiceUnavailable, nil, "store"},
	} {
		var reasons, invalid []string
		edge := sessionHTTP{
			observeInvalid: func(detail string) { invalid = append(invalid, detail) },
			admitUpload: func(context.Context, string, sessionprivacy.PrepareCaptures, float64, func() error) error {
				return test.err
			},
			observeCustody: func(reason string) { reasons = append(reasons, reason) },
		}
		response := httptest.NewRecorder()
		edge.admit(response, httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, bytes.NewReader(body)),
			sessionOwnerProof{uid: uid})
		if tag := response.Header().Get("X-Omi-Session-Rejection"); tag != test.tag {
			t.Errorf("rejection tag = %q, want %q", tag, test.tag)
		}
		var wantDetail string
		switch test.tag {
		case "receipt_conflict":
			wantDetail = "receipt_conflict"
		case "invalid_input":
			wantDetail = "unknown"
		}
		if got := response.Header().Get("X-Omi-Session-Rejection-Detail"); got != wantDetail {
			t.Errorf("detail = %q, want %q", got, wantDetail)
		}
		if (wantDetail == "" && len(invalid) != 0) || (wantDetail != "" && !slices.Equal(invalid, []string{wantDetail})) {
			t.Errorf("unexpected invalid observations: %v", invalid)
		}
		if response.Code != test.status || !slices.Equal(reasons, test.reason) {
			t.Errorf("admission with %v = status %d reasons %v, want %d %v", test.err, response.Code, reasons, test.status, test.reason)
		}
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
	edge := sessionHTTP{queue: q, store: store, intake: session.Intake{Queue: q, Store: store}, admitUpload: privacy.AdmitPrepared, byok: true}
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

var sessionDB, batchDB pgtest.Template

func TestMain(m *testing.M) {
	defer sessionDB.Close()
	defer batchDB.Close()
	m.Run()
}

func openSessionHTTPTestStores(t *testing.T) (*sessionstore.Store, sessionprivacy.Store, *pgxpool.Pool, *queue.Store) {
	t.Helper()
	ctx := t.Context()
	h := queuetest.Clone(t, &sessionDB, func(pool *pgxpool.Pool, q *queue.Store) error {
		if err := sessionstore.New(pool, q).Migrate(ctx); err != nil {
			return err
		}
		return sessionprivacy.New(pool).Migrate(ctx)
	})
	pool, err := pgxpool.New(ctx, h.URL)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	return sessionstore.New(pool, h.Store), sessionprivacy.New(pool), pool, h.Store
}

func TestSessionAdmissionAppendsToOneHandleAcrossRequests(t *testing.T) {
	ctx := t.Context()
	store, privacy, _, q := openSessionHTTPTestStores(t)
	edge := sessionHTTP{queue: q, store: store, intake: session.Intake{Queue: q, Store: store}, admitUpload: privacy.AdmitPrepared}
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
		wantDetail := tc.tag
		if tc.tag == "wav" {
			wantDetail = "wav_header"
		}
		if got := response.Header().Get("X-Omi-Session-Rejection-Detail"); got != wantDetail {
			t.Errorf("got detail %q, want %q", got, wantDetail)
		}
		if tag := response.Header().Get("X-Omi-Session-Rejection"); response.Code != http.StatusUnprocessableEntity || tag != tc.tag {
			t.Errorf("got %d %q, want 422 %q", response.Code, tag, tc.tag)
		}
	}
}

func TestSessionAdmission422Detail(t *testing.T) {
	wire := sessionAdmissionWire{Version: 1, Files: 1, Lane: "fresh",
		Keys:   []session.IdempotencyKey{session.Key("owner", 99, sha256.Sum256(nil))},
		Chunks: []sessionAudioWire{{Bytes: silentSessionWAV(), Capture: 100, Route: session.GPU, Meta: session.Metadata{EngineEpoch: 1}}}}
	var observations []string
	edge := sessionHTTP{
		observeInvalid: func(detail string) { observations = append(observations, detail) },
		admitUpload: func(_ context.Context, _ string, _ sessionprivacy.PrepareCaptures, _ float64, admit func() error) error {
			return admit()
		},
	}
	for _, tc := range []struct{ tag, detail string }{
		{"invalid_input", "prepare_manifest_key"},
		{"wav", "wav_header"},
		{"manifest", "manifest_key"},
	} {
		switch tc.tag {
		case "wav":
			wire.Chunks[0].Bytes = []byte("private-audio")
		case "manifest":
			wire.Keys[0] = "private-key"
		}
		body, err := json.Marshal(wire)
		if err != nil {
			t.Fatal(err)
		}
		response := httptest.NewRecorder()
		edge.admit(response, httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, bytes.NewReader(body)), sessionOwnerProof{uid: "owner"})
		expected := httptest.NewRecorder()
		batchComputeError(expected, http.StatusUnprocessableEntity)
		if response.Body.String() != expected.Body.String() {
			t.Fatalf("422 body changed: %s", response.Body.String())
		}
		if !slices.Equal(observations, []string{tc.detail}) {
			t.Errorf("observed %v, want only %s", observations, tc.detail)
		}
		observations = nil
		if response.Code != http.StatusUnprocessableEntity || response.Header().Get("X-Omi-Session-Rejection") != tc.tag || response.Header().Get("X-Omi-Session-Rejection-Detail") != tc.detail {
			t.Errorf("want 422 %s/%s, got %d %v", tc.tag, tc.detail, response.Code, response.Header())
		}
	}
}
