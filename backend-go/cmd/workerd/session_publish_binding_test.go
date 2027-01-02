package main

import (
	"errors"
	"net/http"
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// publishedNative is a finished recording whose native batch words are shown.
func publishedNative(t *testing.T) *recordFixture {
	t.Helper()
	f := openRecordFixture(t, nil)
	if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}); code != http.StatusOK {
		t.Fatalf("native admission = %d", code)
	}
	f.settle()
	for range 2 {
		if err := f.runtime.publish(t.Context()); err != nil {
			t.Fatal(err)
		}
	}
	if got := f.transcript(); !slices.Equal(got, []string{"Batch words."}) {
		t.Fatalf("native transcript: %v", got)
	}
	return f
}

func TestUploadAfterNativePublication(t *testing.T) {
	t.Parallel()
	f := publishedNative(t)
	ctx := t.Context()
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

// The words the owner edited stay the words they edited: sound from outside the recording is
// refused as it is after any publication, and starts its own conversation. An unedited row,
// and one with no words yet, still takes it.
func TestUploadLeavesAnEditedNativeRecording(t *testing.T) {
	t.Parallel()
	for name, tc := range map[string]struct {
		edit    map[string]any
		refused bool
	}{
		"starred":           {map[string]any{"starred": true}, true},
		"renamed":           {map[string]any{"user_title": "Mine"}, true},
		"foldered":          {map[string]any{"folder_user_set": true}, true},
		"corrected":         {map[string]any{"has_transcript_corrections": true}, true},
		"unedited":          {nil, false},
		"starred, no words": {map[string]any{"starred": true, "has_content": false, "transcript_segments": []any{}}, false},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f := publishedNative(t)
			ctx := t.Context()
			f.edit("recording", map[string]any{"recording": true, "client_device_id": "ios_01234567"})
			before := f.transcript()
			if tc.edit["has_content"] == false {
				before = nil
			}
			f.edit("recording", tc.edit)
			row := session.Session{UID: f.uid, ID: "phone", Kind: session.ExternalUpload, Revision: 1,
				CaptureStart: recordCapture + 5, CaptureEnd: recordCapture + 21, Metadata: session.Metadata{ClientDeviceID: "ios_01234567"}}
			chunk := session.Chunk{UID: f.uid, SessionID: row.ID, Key: "after", Kind: row.Kind, State: session.Complete, ResultRevision: 1,
				CaptureStart: recordCapture + 20, CaptureEnd: row.CaptureEnd, SpeechSeconds: .75,
				Result: []byte(`{"audio_seconds":1,"speech_seconds":0.75,"words":[{"word":"Later","timestamp":[0,0.75]}],"diarization":{"turns":[{"start":0,"end":0.75,"speaker":"SPEAKER_00"}]}}`)}
			var flushed error
			f.scope(func(a queue.Admitting) error {
				live := "recording"
				row.DeviceTarget = &live
				target, err := f.runtime.writer.Initialize(ctx, a, row)
				if err != nil {
					return err
				}
				if !target.Live || target.ID != live {
					t.Fatalf("binding: %+v", target)
				}
				row.Live, row.ConversationID, row.Protection = true, target.ID, target.Protection
				flushed = f.runtime.writer.Flush(ctx, a, row, []session.Chunk{chunk})
				return nil
			})
			var closed session.ClosedError
			if got := errors.As(flushed, &closed); got != tc.refused || !got && flushed != nil {
				t.Fatalf("flush: %v", flushed)
			}
			if !tc.refused {
				if got := f.transcript(); !slices.Equal(got, append(before, "Later")) {
					t.Fatalf("transcript: %v", got)
				}
				return
			}
			if !slices.Equal(closed.Keys, []session.IdempotencyKey{"after"}) || closed.Untouched || !slices.Equal(f.transcript(), before) {
				t.Fatalf("refusal %+v, transcript %v", closed, f.transcript())
			}
		})
	}
}
