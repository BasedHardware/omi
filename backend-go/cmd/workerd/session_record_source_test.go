package main

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"testing/synctest"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/recordaudio"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSourceCrashMissingAndResume(t *testing.T) {
	t.Parallel()
	f := openRecordFixture(t, nil)
	owner := f.uid
	f.edge.recordSlots = make(chan struct{}, recordReadSlots)
	block := speechSessionWAV(60)[44:]
	inventory := recordaudio.Summary{}
	for i := range 31 {
		inventory.Pieces = append(inventory.Pieces, recordaudio.Piece{Bucket: "b", Path: "a", Generation: int64(i + 1), Metageneration: 1})
	}
	source := recordSource{Revision: 1, Meta: session.Metadata{EngineEpoch: 1, Fresh: true, ConversationID: "recording", Language: "multi"}, Tail: recordaudio.Tail{Inventory: inventory.InventoryDigest(), Current: recordCapture + 1860}}
	objects := &memoryObjects{}
	f.edge.intake.Objects = objects
	parts := 31
	crash := false
	f.edge.walkRecord = func(_ context.Context, uid, id string, emit func(string, string, int64, int64, float64, []byte) error) error {
		if uid != owner || id != "recording" {
			t.Fatal("scope")
		}
		for i := range parts {
			if err := emit("b", "a", int64(i+1), 1, recordCapture+float64(i*60), block); err != nil {
				return err
			}
			if crash && i == 29 {
				return errors.New("interrupted")
			}
		}
		return nil
	}
	m, err := f.edge.readRecord(t.Context(), sessionOwnerProof{uid: owner}, source, nil)
	if err != nil || len(m.Keys) != 2 {
		t.Fatal(m, err)
	}
	source.Digest = m.Digest
	record := sessionRecordWire{Kind: session.NativeRecord, Source: &source, RecordRanges: m.Ranges, Finish: &f.finish}
	wire := sessionAdmissionWire{Version: 1, Files: 2, Lane: "fresh", Keys: m.Keys, sessionRecordWire: record}
	crash = true
	if f.post(owner, wire) != 422 || objects.creates != 1 || f.count("SELECT count(*) FROM session_chunks") != 0 {
		t.Fatal("partial admission")
	}
	crash = false
	parts = 1
	if f.post(owner, wire) != 422 || f.count("SELECT count(*) FROM sessions") != 0 {
		t.Fatal("missing part published")
	}
	parts = 31
	for range 2 {
		if status := f.post(owner, wire); status != 200 || objects.creates != 2 || f.count("SELECT count(*) FROM session_chunks") != 2 || f.count("SELECT count(*) FROM sessions") != 1 {
			t.Fatal("resume", status)
		}
	}
}

func sourceRequest(ctx context.Context, edge sessionHTTP, wire sessionAdmissionWire) *httptest.ResponseRecorder {
	r := httptest.NewRequestWithContext(ctx, "POST", sessionAdmissionPath, nil)
	w := httptest.NewRecorder()
	edge.admitSource(w, r, sessionOwnerProof{uid: "owner"}, wire)
	return w
}

func recordAllowed(context.Context, string, string, int64) error { return nil }

func testSourceWire() sessionAdmissionWire {
	summary := recordaudio.Summary{Pieces: []recordaudio.Piece{{Bucket: "b", Path: "p", Generation: 1, Metageneration: 1}}}
	src := &recordSource{Prepare: true, Revision: 1, Tail: recordaudio.Tail{Inventory: summary.InventoryDigest(), Current: recordCapture + 6}, Meta: session.Metadata{EngineEpoch: 1, Fresh: true, ConversationID: "recording", Language: "multi"}}
	return sessionAdmissionWire{Version: 1, Lane: "fresh", Source: src, Kind: session.NativeRecord}
}

func TestRecordBurst(t *testing.T) {
	var busy, reads atomic.Int32
	entered := make(chan struct{}, 16)
	edge := sessionHTTP{nativeRecord: true, recordReadable: recordAllowed, recordSlots: make(chan struct{}, recordReadSlots), observeIntake: func(outcome string) {
		if outcome == "record_busy" {
			busy.Add(1)
		}
	}}
	edge.walkRecord = func(ctx context.Context, _, _ string, _ func(string, string, int64, int64, float64, []byte) error) error {
		reads.Add(1)
		entered <- struct{}{}
		<-ctx.Done()
		return ctx.Err()
	}
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	done := make(chan *httptest.ResponseRecorder, 16)
	for range 2 {
		go func() { done <- sourceRequest(ctx, edge, testSourceWire()) }()
		select {
		case <-entered:
		case <-time.After(3 * time.Second):
			t.Fatal("read did not start")
		}
	}
	for i := range 12 {
		go func() {
			wire := testSourceWire()
			wire.Source.Prepare = i%2 == 0
			done <- sourceRequest(ctx, edge, wire)
		}()
	}
	for range 12 {
		select {
		case w := <-done:
			if w.Code != 503 || w.Header().Get("X-Omi-Session-Rejection") != "record_busy" {
				t.Fatal(w.Code, w.Header())
			}
		case <-time.After(3 * time.Second):
			t.Fatal("waited for slot")
		}
	}
	cancel()
	for range 2 {
		if w := <-done; w.Code != 503 || w.Header().Get("X-Omi-Session-Rejection") != "record_timeout" {
			t.Fatal(w.Code, w.Header())
		}
	}
	if reads.Load() != 2 || busy.Load() != 12 || len(edge.recordSlots) != 0 {
		t.Fatal(reads.Load(), busy.Load(), len(edge.recordSlots))
	}
	edge.walkRecord = func(context.Context, string, string, func(string, string, int64, int64, float64, []byte) error) error {
		return errors.New("missing")
	}
	if w := sourceRequest(t.Context(), edge, testSourceWire()); w.Code != 503 || len(edge.recordSlots) != 0 {
		t.Fatal("leaked on failure")
	}
}

// The edge has no store, queue or intake, so any write would panic.
func TestRecordPrepareOnly(t *testing.T) {
	reads := 0
	edge := sessionHTTP{recordReadable: recordAllowed, recordSlots: make(chan struct{}, recordReadSlots)}
	edge.walkRecord = func(_ context.Context, _, _ string, emit func(string, string, int64, int64, float64, []byte) error) error {
		reads++
		return emit("b", "p", 1, 1, 1700000000.5, []byte{1, 0, 2, 0})
	}
	wire := testSourceWire()
	wire.Source.Tail.Current = 1700000000.5
	for _, prepare := range []bool{true, false} {
		wire.Source.Prepare = prepare
		if w := sourceRequest(t.Context(), edge, wire); w.Code != 403 || reads != 0 {
			t.Fatal("record kinds are off", prepare, w.Code, reads)
		}
	}
	edge.nativeRecord = true
	wire.Source.Prepare = true
	w := sourceRequest(t.Context(), edge, wire)
	// The same key is asserted by test_unit_bytes_and_key_match_workerd in backend/tests/unit/test_record_parity_shadow.py.
	if w.Code != 200 || !strings.Contains(w.Body.String(), "b238d2cb4f03f532609adb4f1e01d234131e3488de2c56bbcc3f5bc67a9febb4") {
		t.Fatal(w.Code, w.Body)
	}
	var intakes []string
	edge.observeIntake = func(outcome string) { intakes = append(intakes, outcome) }
	wire.Source.Tail.Inventory = strings.Repeat("0", 64)
	if w := sourceRequest(t.Context(), edge, wire); w.Code != 503 || w.Header().Get("X-Omi-Session-Rejection") != "record_inventory" || len(edge.recordSlots) != 0 || !slices.Equal(intakes, []string{"record_inventory"}) {
		t.Fatal(w.Code, w.Header(), intakes)
	}
}

func TestRecordDeadlineAndGeneration(t *testing.T) {
	f := openRecordBench(t, true)
	edge := f.edge
	edge.recordReadable = recordAllowed
	edge.recordSlots = make(chan struct{}, recordReadSlots)
	wire := testSourceWire()
	generation := int64(1)
	block := speechSessionWAV(6)[44:]
	edge.walkRecord = func(_ context.Context, _, _ string, emit func(string, string, int64, int64, float64, []byte) error) error {
		return emit("b", "p", generation, 1, recordCapture, block)
	}
	m, err := edge.readRecord(t.Context(), sessionOwnerProof{uid: "owner"}, *wire.Source, nil)
	if err != nil {
		t.Fatal(err)
	}
	wire.Files, wire.Keys, wire.RecordRanges, wire.Source.Digest = 1, m.Keys, m.Ranges, m.Digest
	wire.Source.Prepare = false
	generation++
	if w := sourceRequest(t.Context(), edge, wire); w.Code != 422 {
		t.Fatal("generation changed", w.Code)
	}
	if limit, _ := edge.admissionLimit(sessionOwnerProof{}); limit != 25*time.Second {
		t.Fatal(limit)
	}
	for _, prepare := range []bool{true, false} {
		wire.Source.Prepare = prepare
		called := false
		edge.walkRecord = func(ctx context.Context, _, _ string, _ func(string, string, int64, int64, float64, []byte) error) error {
			called = true
			<-ctx.Done()
			return ctx.Err()
		}
		ctx, cancel := context.WithTimeout(t.Context(), 250*time.Millisecond)
		w := sourceRequest(ctx, edge, wire)
		cancel()
		if !called || w.Code != 503 || w.Header().Get("X-Omi-Session-Rejection") != "record_timeout" || len(edge.recordSlots) != 0 {
			t.Fatal(prepare, called, w.Code, w.Header())
		}
	}
	if f.count("SELECT count(*) FROM session_chunks") != 0 {
		t.Fatal("published after refusal")
	}
}

// The refused prepare must not open one object, whichever authority row refuses it.
func TestRecordPrepareRefusesBeforeReadingFencedAudio(t *testing.T) {
	t.Parallel()
	const (
		card    = "users/owner/conversations/recording"
		user    = "users/owner"
		gone    = "users/owner/deleted_conversations/recording"
		account = "account_deletions/owner"
		hold    = "legal_holds/owner"
	)
	held := func(active any, issuer string) map[string]map[string]any {
		return map[string]map[string]any{hold: {"schema_version": "legal_hold.v1", "issuer": issuer, "active": active}}
	}
	privacy := "batch_pipeline_privacy/" + digestRecording("owner")
	kept := map[string]any{"private_cloud_sync_enabled": true, "deleted": false}
	for name, c := range map[string]struct {
		docs   map[string]map[string]any
		status int
	}{
		"live":                 {nil, http.StatusOK},
		"tombstone":            {map[string]map[string]any{gone: {"conversation_id": "recording"}}, http.StatusGone},
		"empty tombstone":      {map[string]map[string]any{gone: {}}, http.StatusGone},
		"deleted row":          {map[string]map[string]any{card: {"private_cloud_sync_enabled": true, "deleted": true}}, http.StatusGone},
		"recording sync off":   {map[string]map[string]any{card: {"private_cloud_sync_enabled": false}}, http.StatusGone},
		"missing row":          {map[string]map[string]any{card: nil}, http.StatusGone},
		"account sync off":     {map[string]map[string]any{user: {"private_cloud_sync_enabled": false}}, http.StatusGone},
		"end-to-end encrypted": {map[string]map[string]any{user: {"data_protection_level": "e2ee"}}, http.StatusGone},
		"protection migration": {map[string]map[string]any{user: {"migration_status": map[string]any{"target_level": "enhanced"}}}, http.StatusGone},
		"generation changed":   {map[string]map[string]any{privacy: {"generation": int64(5)}}, http.StatusGone},
		"purging":              {map[string]map[string]any{privacy: {"generation": int64(4), "purging": true}}, http.StatusGone},
		"account deletion":     {map[string]map[string]any{account: {"wipe_status": "pending"}}, http.StatusGone},
		"missing account":      {map[string]map[string]any{user: nil}, http.StatusGone},
		"legal hold":           {held(true, "admin"), http.StatusGone},
		"released hold":        {held(false, "legal_hold_service"), http.StatusOK},
		"malformed hold":       {held("yes", "admin"), http.StatusServiceUnavailable},
		"untrusted hold":       {held(false, "someone"), http.StatusServiceUnavailable},
		"held recording":       {map[string]map[string]any{card: {"private_cloud_sync_enabled": true, "legal_hold": true}}, http.StatusGone},
		"held account row":     {map[string]map[string]any{user: {"legal_hold": true}}, http.StatusGone},
		"active account row":   {map[string]map[string]any{user: {"legal_hold_active": true}}, http.StatusGone},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			docs := map[string]map[string]any{user: {"data_protection_level": "enhanced"}, card: kept, privacy: {"generation": int64(4)}}
			for path, fields := range c.docs {
				docs[path] = fields
				if fields == nil {
					delete(docs, path)
				}
			}
			bench := docstoretest.Open(t)
			bench.SetAll(t, docs)
			reads := 0
			edge := sessionHTTP{nativeRecord: true, recordSlots: make(chan struct{}, recordReadSlots),
				recordReadable: sessionprivacy.RecordReads(bench.Store),
				walkRecord: func(_ context.Context, _, _ string, emit func(string, string, int64, int64, float64, []byte) error) error {
					reads++
					return emit("b", "p", 1, 1, 1700000000.5, []byte{1, 0, 2, 0})
				}}
			wire := testSourceWire()
			wire.Source.Tail.Current, wire.Source.Meta.PrivacyGeneration = 1700000000.5, 4
			w := sourceRequest(t.Context(), edge, wire)
			allowed := c.status == http.StatusOK
			tag := map[int]string{http.StatusGone: "privacy", http.StatusServiceUnavailable: "privacy_unavailable"}[c.status]
			if w.Code != c.status || (reads == 1) != allowed || w.Header().Get("X-Omi-Session-Rejection") != tag {
				t.Fatal(w.Code, reads, w.Header())
			}
		})
	}
}

func TestRecordPrepareStopsReadingOnceFenced(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		refusal error
		status  int
		tag     string
	}{
		"deleted":               {session.PrivacyRefusal(false, true), http.StatusGone, "privacy"},
		"authority unavailable": {errors.New("unavailable"), http.StatusServiceUnavailable, "privacy_unavailable"},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			synctest.Test(t, func(t *testing.T) {
				var fenced atomic.Bool
				reads := 0
				edge := sessionHTTP{nativeRecord: true, recordSlots: make(chan struct{}, recordReadSlots),
					recordReadable: func(context.Context, string, string, int64) error {
						if fenced.Load() {
							return c.refusal
						}
						return nil
					},
					walkRecord: func(ctx context.Context, _, _ string, _ func(string, string, int64, int64, float64, []byte) error) error {
						for range 20 {
							if ctx.Err() != nil {
								return ctx.Err()
							}
							reads++
							select {
							case <-time.After(700 * time.Millisecond):
							case <-ctx.Done():
							}
							fenced.Store(true)
						}
						return nil
					}}
				w := sourceRequest(t.Context(), edge, testSourceWire())
				if w.Code != c.status || w.Header().Get("X-Omi-Session-Rejection") != c.tag || reads != 2 || len(edge.recordSlots) != 0 {
					t.Fatal(w.Code, reads, len(edge.recordSlots))
				}
				edge.recordReadable = nil
				if w := sourceRequest(t.Context(), edge, testSourceWire()); w.Code != http.StatusServiceUnavailable || w.Header().Get("X-Omi-Session-Rejection") != "privacy_unavailable" || reads != 2 {
					t.Fatal("read without a privacy authority", w.Code, reads)
				}
			})
		})
	}
}
