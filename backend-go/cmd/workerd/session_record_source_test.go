package main

import (
	"context"
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/recordaudio"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSourceCrashMissingAndResume(t *testing.T) {
	f := openRecordFixture(t, nil)
	source := recordSource{Revision: 1, Meta: session.Metadata{EngineEpoch: 1, Fresh: true, ConversationID: "recording", Language: "multi"}, Tail: recordaudio.Tail{Current: recordCapture + 64}}
	objects := &memoryObjects{}
	f.edge.intake.Objects = objects
	parts := 2
	crash := false
	f.edge.walkRecord = func(_ context.Context, uid, id string, emit func(float64, []byte) error) error {
		if uid != f.uid || id != "recording" {
			t.Fatal("scope")
		}
		for i := range parts {
			if err := emit(recordCapture+float64(i*58), f.audio[44:]); err != nil {
				return err
			}
			if crash && i == 1 {
				return errors.New("interrupted")
			}
		}
		return nil
	}
	m, err := f.edge.readRecord(t.Context(), sessionOwnerProof{uid: f.uid}, source, nil)
	if err != nil || len(m.Keys) != 2 {
		t.Fatal(m, err)
	}
	record := sessionRecordWire{Kind: session.NativeRecord, Source: &source, RecordRanges: m.Ranges, Finish: &f.finish}
	wire := sessionAdmissionWire{Version: 1, Files: 2, Lane: "fresh", Keys: m.Keys, sessionRecordWire: record}
	crash = true
	if f.post(f.uid, wire) != 422 || objects.creates != 1 || f.count("SELECT count(*) FROM session_chunks") != 0 {
		t.Fatal("partial admission")
	}
	crash = false
	parts = 1
	if f.post(f.uid, wire) != 422 || f.count("SELECT count(*) FROM sessions") != 0 {
		t.Fatal("missing part published")
	}
	parts = 2
	for range 2 {
		if status := f.post(f.uid, wire); status != 200 || objects.creates != 2 || f.count("SELECT count(*) FROM session_chunks") != 2 || f.count("SELECT count(*) FROM sessions") != 1 {
			t.Fatal("resume", status)
		}
	}
}
