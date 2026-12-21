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
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestNativeRecordGateIsClosedValuedInConfigAndPreflight(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		raw       string
		set, want bool
		valid     bool
	}{
		{"", false, false, true}, {"", true, false, true}, {"off", true, false, true}, {"on", true, true, true},
		{"true", true, false, false}, {"ON", true, false, false}, {"1", true, false, false}, {" on", true, false, false},
	} {
		got, err := parseNativeRecord(tc.raw, tc.set)
		if got != tc.want || (err == nil) != tc.valid {
			t.Errorf("parse %q (set %v) = %v, %v", tc.raw, tc.set, got, err)
		}
	}
	cfg, err := readConfig(envLookup(fixtureEnv()), false)
	if err != nil || cfg.session.nativeRecord {
		t.Fatalf("default must be off: %v %v", cfg.session.nativeRecord, err)
	}
	env := fixtureEnv()
	env[nativeRecordEnv] = "on"
	if cfg, err = readConfig(envLookup(env), false); err != nil || !cfg.session.nativeRecord {
		t.Fatalf("on: %v %v", cfg.session.nativeRecord, err)
	}
	env[nativeRecordEnv] = "enabled-SECRET"
	if _, err = readConfig(envLookup(env), false); err == nil || !strings.Contains(err.Error(), nativeRecordEnv) ||
		strings.Contains(err.Error(), "SECRET") {
		t.Fatalf("startup must refuse an invalid gate without echoing it: %v", err)
	}
	fake := &fakeProbes{}
	report, out, err := runFakePreflight(t, env, fake)
	want := []checkResult{{checkConfig, statusFailed, causeInvalid}}
	if err == nil || report.Verdict != verdictFail || len(report.Checks) != 1 || report.Checks[0] != want[0] ||
		len(fake.calls) != 0 || strings.Contains(out, "SECRET") {
		t.Fatalf("preflight must fail the gate before any probe: %+v %v", report, err)
	}
}

// memoryObjects stages admitted audio in memory for intake tests.
type memoryObjects struct {
	mu               sync.Mutex
	objects          map[session.IdempotencyKey][]byte
	creates, deletes int
}

func (m *memoryObjects) Stage(_ context.Context, a queue.Admitting, key session.IdempotencyKey, audio []byte) (session.ObjectRef, error) {
	if err := a.Err(); err != nil {
		return session.ObjectRef{}, err
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.objects == nil {
		m.objects = map[session.IdempotencyKey][]byte{}
	}
	if _, exists := m.objects[key]; !exists {
		m.creates++
		m.objects[key] = bytes.Clone(audio)
	}
	return session.ObjectRef{URI: "gs://memory/" + string(key), Generation: 1}, nil
}

func (m *memoryObjects) Open(_ context.Context, _ queue.Admitting, key session.IdempotencyKey, _ session.ObjectRef) ([]byte, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	return bytes.Clone(m.objects[key]), nil
}

func (m *memoryObjects) Delete(_ context.Context, _ queue.Admitting, key session.IdempotencyKey, _ session.ObjectRef) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.deletes++
	delete(m.objects, key)
	return nil
}

// speechSessionWAV is seconds of mono PCM16 at 16 kHz with one audible sample.
func speechSessionWAV(seconds int) []byte {
	data := make([]byte, seconds*32000)
	binary.LittleEndian.PutUint16(data[2:], 4000)
	var wav bytes.Buffer
	wav.WriteString("RIFF")
	put := func(n uint32) { wav.Write(binary.LittleEndian.AppendUint32(nil, n)) }
	put(uint32(36 + len(data)))
	wav.WriteString("WAVEfmt ")
	put(16)
	put(0x00010001)
	put(16000)
	put(32000)
	put(0x00100002)
	wav.WriteString("data")
	put(uint32(len(data)))
	wav.Write(data)
	return wav.Bytes()
}

type recordBench struct {
	t       *testing.T
	store   *sessionstore.Store
	privacy sessionprivacy.Store
	pool    *pgxpool.Pool
	queue   *queue.Store
	edge    sessionHTTP
}

func openRecordBench(t *testing.T, enabled bool) recordBench {
	t.Helper()
	store, privacy, pool, q := openSessionHTTPTestStores(t)
	edge := sessionHTTP{queue: q, store: store, admitUpload: privacy.Admit, nativeRecord: enabled,
		intake: session.Intake{Queue: q, Store: store, Objects: &memoryObjects{}}}
	return recordBench{t: t, store: store, privacy: privacy, pool: pool, queue: q, edge: edge}
}

func (b recordBench) post(uid string, wire sessionAdmissionWire) int {
	b.t.Helper()
	body, err := json.Marshal(wire)
	if err != nil {
		b.t.Fatal(err)
	}
	response := httptest.NewRecorder()
	b.edge.admit(response, httptest.NewRequestWithContext(b.t.Context(), http.MethodPost, sessionAdmissionPath, bytes.NewReader(body)), sessionOwnerProof{uid: uid})
	return response.Code
}

func (b recordBench) count(query string) int {
	b.t.Helper()
	var n int
	if err := b.pool.QueryRow(b.t.Context(), query).Scan(&n); err != nil {
		b.t.Fatal(err)
	}
	return n
}

const recordCapture = 1700000400

func recordAdmission(audio []byte, record sessionRecordWire) sessionAdmissionWire {
	return sessionAdmissionWire{Version: 1, Files: 1, Lane: "fresh", sessionRecordWire: record,
		Chunks: []sessionAudioWire{{Bytes: audio, Capture: recordCapture, Route: session.GPU,
			Meta: session.Metadata{EngineEpoch: 1, ConversationID: "recording"}}}}
}

func TestSessionAdmissionRefusesRecordKindsWhileOffAndKeepsExternalUploads(t *testing.T) {
	off := openRecordBench(t, false)
	audio := speechSessionWAV(1)
	ranges := []session.RecordRange{{Start: recordCapture, End: recordCapture + 60, Revision: 1}}
	finish := &session.Finish{JobID: "job", Revision: 1, UploadRevision: 1, SealedAt: recordCapture + 60}
	external := func(capture float64, record sessionRecordWire) sessionAdmissionWire {
		return sessionAdmissionWire{Version: 1, Files: 1, Lane: "fresh", sessionRecordWire: record,
			Chunks: []sessionAudioWire{{Bytes: silentSessionWAV(), Capture: capture, Route: session.GPU, Meta: session.Metadata{EngineEpoch: 1}}}}
	}
	if code := off.post("owner", external(100, sessionRecordWire{})); code != http.StatusOK {
		t.Fatalf("external upload while off = %d", code)
	}
	if code := off.post("owner", external(200, sessionRecordWire{Kind: session.ExternalUpload})); code != http.StatusOK {
		t.Fatalf("explicit external upload while off = %d", code)
	}
	for name, tc := range map[string]struct {
		wire sessionAdmissionWire
		want int
	}{
		"native record":              {recordAdmission(audio, sessionRecordWire{Kind: session.NativeRecord, RecordRanges: ranges, Finish: finish}), http.StatusForbidden},
		"WAL":                        {recordAdmission(audio, sessionRecordWire{Kind: session.WAL, RecordRanges: ranges}), http.StatusForbidden},
		"unknown kind":               {recordAdmission(audio, sessionRecordWire{Kind: "phone", RecordRanges: ranges}), http.StatusUnprocessableEntity},
		"external with ranges":       {external(300, sessionRecordWire{RecordRanges: ranges}), http.StatusUnprocessableEntity},
		"external with a Finish":     {external(300, sessionRecordWire{Finish: finish}), http.StatusUnprocessableEntity},
		"native without ranges":      {recordAdmission(audio, sessionRecordWire{Kind: session.NativeRecord}), http.StatusUnprocessableEntity},
		"WAL with a Finish":          {recordAdmission(audio, sessionRecordWire{Kind: session.WAL, RecordRanges: ranges, Finish: finish}), http.StatusUnprocessableEntity},
		"Finish of an unknown seal":  {recordAdmission(audio, sessionRecordWire{Kind: session.NativeRecord, RecordRanges: ranges, Finish: &session.Finish{JobID: "job", Revision: 1, UploadRevision: 2, SealedAt: 9}}), http.StatusUnprocessableEntity},
		"incomplete Finish identity": {recordAdmission(audio, sessionRecordWire{Kind: session.NativeRecord, RecordRanges: ranges, Finish: &session.Finish{Revision: 1, UploadRevision: 1, SealedAt: 9}}), http.StatusUnprocessableEntity},
	} {
		if code := off.post("owner", tc.wire); code != tc.want {
			t.Errorf("%s while off = %d, want %d", name, code, tc.want)
		}
	}
	if n := off.count(`SELECT count(*) FROM session_chunks WHERE kind<>'external_upload'`); n != 0 {
		t.Fatalf("a refused admission wrote %d record chunks", n)
	}
	if n := off.count(`SELECT count(*) FROM session_chunks`); n != 2 {
		t.Fatalf("external uploads admitted %d chunks, want 2", n)
	}

	on := openRecordBench(t, true)
	untargeted := recordAdmission(audio, sessionRecordWire{Kind: session.NativeRecord, RecordRanges: ranges})
	untargeted.Chunks[0].Meta.ConversationID = ""
	untrusted := recordAdmission(audio, sessionRecordWire{Kind: session.NativeRecord, RecordRanges: ranges})
	untrusted.Chunks[0].Meta.UntrustedCapture = true
	outside := recordAdmission(audio, sessionRecordWire{Kind: session.NativeRecord,
		RecordRanges: []session.RecordRange{{Start: 1, End: 2, Revision: 1}}})
	for name, wire := range map[string]sessionAdmissionWire{
		"native without a target": untargeted, "native with an untrusted capture": untrusted, "chunk outside the seal": outside,
		"native without ranges": recordAdmission(audio, sessionRecordWire{Kind: session.NativeRecord}),
		// Matches #27907 sessionstore contract: all-silent record uploads bind no session and are refused with 422.
		"native all silent": recordAdmission(silentSessionWAV(), sessionRecordWire{Kind: session.NativeRecord, RecordRanges: ranges, Finish: finish}),
		"WAL with a Finish": recordAdmission(audio, sessionRecordWire{Kind: session.WAL, RecordRanges: ranges, Finish: finish}),
	} {
		if code := on.post("owner", wire); code != http.StatusUnprocessableEntity {
			t.Errorf("%s while on = %d, want 422", name, code)
		}
	}
	if n := on.count(`SELECT count(*) FROM session_chunks`); n != 0 {
		t.Fatalf("malformed record admissions wrote %d chunks", n)
	}
}

func TestPythonNativeRecordAdmission(t *testing.T) {
	b := openRecordBench(t, true)
	if _, err := b.pool.Exec(t.Context(), `INSERT INTO queue_tenants(uid) VALUES ('owner') ON CONFLICT DO NOTHING;
 INSERT INTO session_record_retention(uid,conversation_id,blocked) VALUES ('owner','recording',false)`); err != nil {
		t.Fatal(err)
	}
	audio := speechSessionWAV(1)
	key := session.Key("owner", recordCapture, sha256.Sum256(audio))
	// Keep the field names independent of the Go wire tags, as in go_session.Upload.submit.
	body, err := json.Marshal(map[string]any{
		"version": 1, "total_files": 1, "lane": "fresh", "chunk_keys": []string{string(key)}, "kind": "native_record",
		"record_ranges": []map[string]any{{"start": recordCapture, "end": recordCapture + 60, "revision": 1}},
		"finish":        map[string]any{"job_id": "job", "revision": 1, "upload_revision": 1, "sealed_at": recordCapture + 60},
		"chunks": []map[string]any{{"wav": audio, "capture_at": recordCapture, "route": "gpu",
			"meta": map[string]any{"engine_epoch": 1, "conversation_id": "recording"}}},
	})
	if err != nil {
		t.Fatal(err)
	}
	response := httptest.NewRecorder()
	b.edge.admit(response, httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, bytes.NewReader(body)), sessionOwnerProof{uid: "owner"})
	if response.Code != http.StatusOK || !strings.Contains(response.Body.String(), `"disposition":"accepted"`) ||
		b.count("SELECT count(*) FROM sessions WHERE kind='native_record' AND target_conversation_id='recording'") != 1 {
		t.Fatalf("native record admission: %d %s", response.Code, response.Body)
	}
}

func TestRecordManifestRefusedBeforeStaging(t *testing.T) {
	b := openRecordBench(t, true)
	objects := &memoryObjects{}
	b.edge.intake.Objects = objects
	audio := speechSessionWAV(1)
	key := session.Key("owner", recordCapture, sha256.Sum256(audio))
	wire := recordAdmission(audio, sessionRecordWire{Kind: session.NativeRecord,
		RecordRanges: []session.RecordRange{{Start: recordCapture, End: recordCapture + 60, Revision: 1}},
		Finish:       &session.Finish{JobID: "job", Revision: 1, UploadRevision: 1, SealedAt: recordCapture + 60}})
	wire.Keys = []session.IdempotencyKey{key, session.Key("owner", recordCapture+1, sha256.Sum256(audio))}
	for _, id := range []string{"", string(key)} {
		wire.ContentID = id
		if code := b.post("owner", wire); code != http.StatusUnprocessableEntity {
			t.Fatalf("record manifest returned %d", code)
		}
	}
	wire.Keys = []session.IdempotencyKey{key}
	for _, record := range []sessionRecordWire{
		wire.sessionRecordWire,
		{Kind: session.ExternalUpload, RecordRanges: wire.RecordRanges},
		{Kind: session.ExternalUpload, Finish: wire.Finish},
		{Kind: session.WAL, RecordRanges: wire.RecordRanges},
	} {
		wire.sessionRecordWire = record
		if code := b.post("owner", wire); code != http.StatusUnprocessableEntity {
			t.Fatalf("multipart record evidence returned %d", code)
		}
	}
	if objects.creates != 0 || b.count("SELECT count(*) FROM session_external_parts") != 0 {
		t.Fatal("refused record manifest staged data")
	}
}

func TestCrashAfterStagePreservesSharedGeneration(t *testing.T) {
	b := openRecordBench(t, true)
	ctx := t.Context()
	objects := &memoryObjects{}
	intake := session.Intake{Queue: b.queue, Store: b.store, Objects: objects}
	input := []session.Audio{{Bytes: speechSessionWAV(1), CaptureStart: recordCapture, Duration: 1, Route: session.GPU}}
	details := session.UploadDetails{Files: 1, Lane: "fresh", EngineEpoch: 1}
	// A sealed epoch forces a transaction failure after the create-only write.
	if _, err := b.store.SealEpoch(ctx, "owner", 1); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		if _, err := intake.AdmitUpload(ctx, "owner", input, details); !errors.Is(err, queue.ErrState) {
			t.Fatalf("expected failure after stage: %v", err)
		}
		if objects.creates != 1 || objects.deletes != 0 || b.count("SELECT count(*) FROM session_chunks") != 0 {
			t.Fatal("failed admission changed shared generation or committed custody")
		}
	}
	details.EngineEpoch++
	receipt, err := intake.AdmitUpload(ctx, "owner", input, details)
	if err != nil || !receipt.Inserted || len(receipt.Chunks) != 1 || receipt.Chunks[0].Object.Generation != 1 ||
		objects.creates != 1 || objects.deletes != 0 {
		t.Fatalf("retry failed to reuse generation: %+v %v", receipt, err)
	}
}

func TestPartialRecordReplayThenCompleteReseal(t *testing.T) {
	b := openRecordFixture(t, nil)
	audio := speechSessionWAV(1)
	page := recordAdmission(audio, sessionRecordWire{Kind: session.NativeRecord})
	content := strings.Repeat("a", 64)
	page.Chunks[0].Meta.PartialContent = content
	fullKey := session.Key(b.uid, recordCapture, sha256.Sum256(audio))
	sum := sha256.Sum256([]byte("partial:" + content + ":" + string(fullKey)))
	page.Keys = []session.IdempotencyKey{session.IdempotencyKey(fmt.Sprintf("%x", sum))}
	for range 2 {
		if code := b.post(b.uid, page); code != http.StatusOK {
			t.Fatalf("page: %d", code)
		}
	}
	if b.count("SELECT count(*) FROM session_chunks WHERE metadata->>'partial_content' IS NOT NULL") != 1 || b.count("SELECT count(*) FROM sessions WHERE finish IS NOT NULL OR record_ranges != '[]'::jsonb") != 0 {
		t.Fatal("replay changed custody or created seal evidence")
	}
	page.Finish = &session.Finish{JobID: "finish", Revision: 1, UploadRevision: 2, SealedAt: recordCapture + 60}
	if code := b.post(b.uid, page); code != http.StatusUnprocessableEntity {
		t.Fatal("partial page claimed Finish without ranges")
	}
	page.RecordRanges = []session.RecordRange{{Start: recordCapture, End: recordCapture + 1, Revision: 2}}
	if code := b.post(b.uid, page); code != http.StatusUnprocessableEntity {
		t.Fatal("partial page claimed Finish")
	}
	full := recordAdmission(audio, page.sessionRecordWire)
	full.Keys = []session.IdempotencyKey{fullKey}
	if code := b.post(b.uid, full); code != http.StatusOK {
		t.Fatalf("reseal: %d", code)
	}
	if b.count("SELECT count(*) FROM session_chunks") != 2 || b.count("SELECT count(*) FROM sessions WHERE finish IS NOT NULL") != 1 {
		t.Fatal("lost full replacement or Finish")
	}
}

func TestPartialRecordReadiness(t *testing.T) {
	const path = "/internal/batch/session-native-ready"
	secret := []byte("synthetic-edge-key-at-least-32-bytes")
	subject := base64.RawURLEncoding.EncodeToString([]byte("owner")) + ":125"
	mac := hmac.New(sha256.New, secret)
	mac.Write([]byte(http.MethodGet + "\n" + path + "\n" + subject))
	for _, enabled := range []bool{false, true} {
		edge := sessionHTTP{secret: secret, clock: clock.Fixed{T: time.Unix(100, 0)}, nativeRecord: enabled}
		mux := http.NewServeMux()
		edge.mount(mux)
		req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil)
		req.Header.Set("X-Omi-Session-Owner", subject+"."+base64.RawURLEncoding.EncodeToString(mac.Sum(nil)))
		response := httptest.NewRecorder()
		mux.ServeHTTP(response, req)
		var ready map[string]any
		if response.Code != http.StatusOK || json.Unmarshal(response.Body.Bytes(), &ready) != nil || ready["partial_record"] != enabled {
			t.Fatal("partial readiness did not match native admission")
		}
	}
}
