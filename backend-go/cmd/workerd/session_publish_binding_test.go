package main

import (
	"net/http"
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestUploadAfterNativePublication(t *testing.T) {
	f := openRecordFixture(t, nil)
	ctx := t.Context()
	if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}); code != http.StatusOK {
		t.Fatalf("native admission = %d", code)
	}
	f.settle()
	for range 2 {
		if err := f.runtime.publish(ctx); err != nil {
			t.Fatal(err)
		}
	}
	if got := f.transcript(); !slices.Equal(got, []string{"Batch words."}) {
		t.Fatalf("native transcript: %v", got)
	}
	// The phone supplies the first second, before the native recognizer heard words.
	row := session.Session{UID: f.uid, ID: "phone", Kind: session.ExternalUpload, Revision: 1,
		CaptureStart: recordCapture, CaptureEnd: recordCapture + 1, Metadata: session.Metadata{ConversationID: "recording"}}
	chunk := session.Chunk{UID: f.uid, SessionID: row.ID, Key: "first", Kind: row.Kind, State: session.Complete, ResultRevision: 1,
		CaptureStart: row.CaptureStart, CaptureEnd: row.CaptureEnd, SpeechSeconds: .75,
		Result: []byte(`{"audio_seconds":1,"speech_seconds":0.75,"words":[{"word":"Hello","timestamp":[0,0.75]}],"diarization":{"turns":[{"start":0,"end":0.75,"speaker":"SPEAKER_00"}]}}`)}
	f.scope(func(a queue.Admitting) error {
		target, err := f.runtime.writer.Initialize(ctx, a, row)
		if err != nil {
			return err
		}
		if !target.Live || target.ID != "recording" {
			t.Fatalf("binding: %+v", target)
		}
		row.Live, row.ConversationID, row.Protection = true, target.ID, target.Protection
		for range 2 {
			if err := f.runtime.writer.Flush(ctx, a, row, []session.Chunk{chunk}); err != nil {
				return err
			}
		}
		return nil
	})
	if got := f.transcript(); !slices.Equal(got, []string{"Hello", "Batch words."}) {
		t.Fatalf("after upload and replay: %v", got)
	}
}
