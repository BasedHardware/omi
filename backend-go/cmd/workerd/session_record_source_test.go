package main

import (
	"context"
	"errors"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/recordaudio"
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

func testSourceWire() sessionAdmissionWire {
	summary := recordaudio.Summary{Pieces: []recordaudio.Piece{{Bucket: "b", Path: "p", Generation: 1, Metageneration: 1}}}
	src := &recordSource{Prepare: true, Revision: 1, Tail: recordaudio.Tail{Inventory: summary.InventoryDigest(), Current: recordCapture + 6}, Meta: session.Metadata{EngineEpoch: 1, Fresh: true, ConversationID: "recording", Language: "multi"}}
	return sessionAdmissionWire{Version: 1, Lane: "fresh", Source: src, Kind: session.NativeRecord}
}

func TestRecordBurst(t *testing.T) {
	var busy, reads atomic.Int32
	entered := make(chan struct{}, 16)
	edge := sessionHTTP{nativeRecord: true, recordSlots: make(chan struct{}, recordReadSlots), observeIntake: func(outcome string) {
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
	edge := sessionHTTP{recordSlots: make(chan struct{}, recordReadSlots)}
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
	wire.Source.Tail.Inventory = strings.Repeat("0", 64)
	if w := sourceRequest(t.Context(), edge, wire); w.Code != 503 || w.Header().Get("X-Omi-Session-Rejection") != "record_inventory" || len(edge.recordSlots) != 0 {
		t.Fatal(w.Code, w.Header())
	}
}

func TestRecordDeadlineAndGeneration(t *testing.T) {
	f := openRecordBench(t, true)
	edge := f.edge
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
