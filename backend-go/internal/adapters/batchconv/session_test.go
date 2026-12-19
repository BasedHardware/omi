package batchconv

import (
	"errors"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const testSessionOwner = "session-owner"

func sessionResult(row session.Session, capture float64, text string) session.Chunk {
	return session.Chunk{
		UID: row.UID, Key: session.IdempotencyKey(text), SessionID: row.ID, State: session.Complete,
		CaptureStart: capture, CaptureEnd: capture + 1, SpeechSeconds: .75,
		Result: []byte(`{"audio_seconds":1,"speech_seconds":0.75,"words":[{"word":"` + text + `","timestamp":[0,0.75]}],
			"diarization":{"turns":[{"start":0,"end":0.75,"speaker":"SPEAKER_00"}]}}`),
	}
}

func testSessionWriter(t *testing.T, db docstoretest.Bench, ops map[string]int) SessionWriter {
	t.Helper()
	return SessionWriter{
		Docs: db.Store, Codec: crypt.New("0123456789abcdef0123456789abcdef"),
		Clock: clock.Fixed{T: time.Unix(200, 0)},
		Count: func(path, op string, n int) { ops[path+"/"+op] += n },
	}
}

func TestSessionPublicationCountsAndDeletionFence(t *testing.T) {
	db := docstoretest.Open(t)
	ctx := t.Context()
	user := db.Raw.Collection("users").Doc(testSessionOwner)
	if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
		t.Fatal(err)
	}
	ops := map[string]int{}
	writer := testSessionWriter(t, db, ops)
	a := queuetest.Admitting(t, testSessionOwner)
	row := session.Session{UID: testSessionOwner, ID: "session", CaptureStart: 100, CaptureEnd: 101, Revision: 1}
	row.Metadata.ClientDeviceID = "ios_01234567"
	target, setupErr := writer.Initialize(ctx, a, row)
	if setupErr != nil || target.ID != row.ID || target.Live {
		t.Fatalf("initialize: %+v %v", target, setupErr)
	}
	row.ConversationID, row.Protection, row.ConversationVersion = target.ID, target.Protection, target.Version
	row.FirstFlush = true
	ref := user.Collection("conversations").Doc(target.ID)
	snap, setupErr := ref.Get(ctx)
	if setupErr != nil || snap.Data()["status"] != "processing" || snap.Data()["structured"] == nil || snap.Data()["home_display"] == nil {
		t.Fatalf("placeholder: %v %v", snap, setupErr)
	}
	chunks := []session.Chunk{sessionResult(row, 100, "speech")}
	chunks[0].ReceivedAt = time.Unix(110, 0)
	var observed []float64
	writer.ObserveAmbientText = func(seconds float64) { observed = append(observed, seconds) }
	if err := writer.Flush(ctx, a, row, chunks); err != nil {
		t.Fatal(err)
	}
	snap, setupErr = ref.Get(ctx)
	if setupErr != nil {
		t.Fatal(setupErr)
	}
	logical, setupErr := decode(writer.Codec, row.UID, snap.Data())
	if setupErr != nil {
		t.Fatal(setupErr)
	}
	var got []string
	for _, segment := range asSegments(logical[transcriptField]) {
		got = append(got, value[string](asMap(segment), "text"))
	}
	if !slices.Equal(got, []string{"Speech"}) {
		t.Fatalf("transcript: %v", got)
	}
	initReads, flushReads := 2, 0
	if _, budgeted := any(writer.Docs).(sessionTransaction); !budgeted {
		initReads++
		flushReads = 2
	}
	if ops["initialize/read"] != initReads || ops["initialize/write"] != 1 || ops["flush/read"] != flushReads || ops["flush/write"] != 1 {
		t.Fatalf("operations: %v", ops)
	}
	t.Logf("first session publication operations %v", ops)
	row.FirstFlush = false
	for _, revision := range []int64{1, 2} {
		row.Revision = revision
		if err := writer.Flush(ctx, a, row, chunks); err != nil {
			t.Fatal(err)
		}
	}
	if ops["flush/write"] != 2 || !slices.Equal(observed, []float64{90}) {
		t.Fatalf("first committed text: %v", observed)
	}
	if _, err := ref.Delete(ctx); err != nil {
		t.Fatal(err)
	}
	row.Revision++
	row.FirstFlush = false
	if err := writer.Flush(ctx, a, row, chunks); !errors.Is(err, session.ErrDeleted) {
		t.Fatalf("flush after delete: %v", err)
	}
	if _, err := writer.Recover(ctx, a, row); !errors.Is(err, session.ErrDeleted) {
		t.Fatalf("recover after delete: %v", err)
	}
	if db.Exists(t, "users/"+testSessionOwner+"/conversations/"+row.ID) || ops["flush/write"] != 2 {
		t.Fatalf("deletion recreated the row or attempted a write: %v", ops)
	}
}

func TestTargetlessSessionRequiresMatchingDevice(t *testing.T) {
	db := docstoretest.Open(t)
	ctx := t.Context()
	user := db.Raw.Collection("users").Doc(testSessionOwner)
	if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
		t.Fatal(err)
	}
	live := user.Collection("conversations").Doc("live")
	if _, err := live.Set(ctx, map[string]any{
		"recording": true, "client_device_id": "ios_01234567", "data_protection_level": "standard",
		"started_at": time.Unix(100, 0), "finished_at": time.Unix(103, 0),
	}); err != nil {
		t.Fatal(err)
	}
	writer := testSessionWriter(t, db, map[string]int{})
	a := queuetest.Admitting(t, testSessionOwner)
	for _, tc := range []struct{ id, device string }{{"missing", ""}, {"other", "android_01234567"}} {
		row := session.Session{UID: testSessionOwner, ID: tc.id, CaptureStart: 100, CaptureEnd: 101, Revision: 1}
		row.Metadata.ClientDeviceID = tc.device
		target, err := writer.Initialize(ctx, a, row)
		if err != nil || target.Live || target.ID != row.ID {
			t.Fatalf("%s device: expected a separate placeholder, got %+v, %v", tc.id, target, err)
		}
	}
	snap, err := live.Get(ctx)
	if err != nil || snap.Data()[sessionBinding] != nil {
		t.Fatalf("unexpected live binding: %v, %v", snap, err)
	}
}

func TestSessionLiveReplaceKeepsTextAndSpeakerEdits(t *testing.T) {
	db := docstoretest.Open(t)
	ctx := t.Context()
	user := db.Raw.Collection("users").Doc(testSessionOwner)
	if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
		t.Fatal(err)
	}
	live := user.Collection("conversations").Doc("live")
	if _, err := live.Set(ctx, map[string]any{
		"id": "live", "client_device_id": "ios_01234567", "recording": true, "status": "processing", "data_protection_level": "standard",
		"started_at": time.Unix(100, 0), "finished_at": time.Unix(103, 0),
		"transcript_segments": []any{map[string]any{
			"id": "edited", "text": "edited by owner", "start": 0.0, "end": 0.75,
			"person_id": "named-speaker", "speaker_label_source": "manual", "speaker": "SPEAKER_01",
		}},
	}); err != nil {
		t.Fatal(err)
	}
	ops := map[string]int{}
	writer := testSessionWriter(t, db, ops)
	a := queuetest.Admitting(t, testSessionOwner)
	row := session.Session{UID: testSessionOwner, ID: "session", CaptureStart: 100, CaptureEnd: 101, Revision: 1}
	row.Metadata.ClientDeviceID = "ios_01234567"
	target, setupErr := writer.Initialize(ctx, a, row)
	if setupErr != nil || target.ID != "live" || !target.Live {
		t.Fatalf("live initialize: %+v %v", target, setupErr)
	}
	row.ConversationID, row.Live = target.ID, target.Live
	if err := writer.Flush(ctx, a, row, []session.Chunk{sessionResult(row, 100, "machine")}); err != nil {
		t.Fatal(err)
	}
	snap, setupErr := live.Get(ctx)
	if setupErr != nil {
		t.Fatal(setupErr)
	}
	if fields := snap.Data(); fields["sync_recorded_end_at"] != time.Unix(101, 0).UTC() ||
		fields["finished_at"] != time.Unix(103, 0).UTC() {
		t.Fatalf("live finish must stay separate from the capture receipt: finish=%v close=%v",
			fields["finished_at"], fields["sync_recorded_end_at"])
	}
	logical, setupErr := decode(writer.Codec, row.UID, snap.Data())
	if setupErr != nil {
		t.Fatal(setupErr)
	}
	segments := asSegments(logical[transcriptField])
	if len(segments) != 1 {
		t.Fatalf("transcript: %v", segments)
	}
	got := asMap(segments[0])
	if got["id"] != "edited" || got["text"] != "edited by owner" || got["person_id"] != "named-speaker" {
		t.Fatalf("live edit did not survive: %v", got)
	}
	reads := 1
	if _, budgeted := any(writer.Docs).(sessionTransaction); !budgeted {
		reads++
	}
	if ops["initialize/read"] != reads || ops["flush/read"] != reads ||
		ops["initialize/write"] != 1 || ops["flush/write"] != 1 {
		t.Fatalf("live publication operations: %v", ops)
	}
	t.Logf("live session operations %v", ops)
}

func asSegments(raw any) []any {
	if items, ok := raw.([]any); ok {
		return items
	}
	return nil
}

func TestDeliberateFinishMarkers(t *testing.T) {
	for _, key := range []string{
		"manual_end", "native_manual_end", "v3_manual_end", "v3_manual_end_requested",
		"v3_end_requested_at", "v3_manual_cut_at", "v3_native_manual_stop",
		"v3_native_manual_input_revision", "v3_finish_requested", "deliberate_finish", "direct_finish",
	} {
		if !deliberateFinish(map[string]any{key: true}) || deliberateFinish(map[string]any{key: false}) {
			t.Errorf("incorrect ambient exclusion for %s", key)
		}
	}
}
