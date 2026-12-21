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

func TestUntrustedPrePairingCaptureQuarantinesAcrossInitializeFlushAndDiscardEmpty(t *testing.T) {
	db := docstoretest.Open(t)
	ctx := t.Context()
	accountCreated := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)
	firstSeen := time.Date(2026, 12, 16, 10, 0, 0, 0, time.UTC)
	now := time.Date(2026, 12, 16, 12, 0, 0, 0, time.UTC)
	deviceID := "AA:BB:CC:DD:EE:FF"

	user := db.Raw.Collection("users").Doc(testSessionOwner)
	if _, err := user.Set(ctx, map[string]any{
		"data_protection_level": "standard",
		"created_at":            accountCreated,
		"first_pairing_seen_at": firstSeen.Format(time.RFC3339),
	}); err != nil {
		t.Fatal(err)
	}

	var observed []float64
	ops := map[string]int{}
	writer := SessionWriter{
		Docs: db.Store, Codec: crypt.New("0123456789abcdef0123456789abcdef"),
		Clock:              clock.Fixed{T: now},
		Count:              func(path, op string, n int) { ops[path+"/"+op] += n },
		ObserveAmbientText: func(lag float64) { observed = append(observed, lag) },
	}
	a := queuetest.Admitting(t, testSessionOwner)

	// Capture starts AFTER created_at (Gap 3) but >15m BEFORE first_pairing_seen_at: must quarantine.
	captureStart := float64(firstSeen.Add(-2 * time.Hour).Unix())
	captureEnd := captureStart + 10
	row := session.Session{
		UID: testSessionOwner, ID: "bss_pre_1",
		CaptureStart: captureStart, CaptureEnd: captureEnd, Revision: 1,
		Metadata: session.Metadata{UntrustedCapture: true, ClientDeviceID: " " + deviceID + " "},
	}
	target, err := writer.Initialize(ctx, a, row)
	if err != nil {
		t.Fatal(err)
	}
	ref := user.Collection("conversations").Doc(target.ID)
	snap, err := ref.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	created := snap.Data()
	if created[quarantineField] != true || created["home_hidden"] != true ||
		created["home_hidden_reason"] != quarantineReason || created["home_list_visible"] != false ||
		created["terminal_no_derived_effects"] != true || created["status"] != "completed" ||
		created["tile_state"] != "done" || created["v3_process_pending"] != false ||
		created["v3_unlocked"] != false || created["summary_due_at"] != nil ||
		created["summary_first_pending_at"] != nil {
		t.Fatalf("unexpected quarantine placeholder fields: %#v", created)
	}
	if gotExp, ok := created[quarantineExpiresField].(time.Time); !ok || !gotExp.Equal(now.Add(quarantineRetention)) {
		t.Fatalf("expires_at = %v (%T), want %v", created[quarantineExpiresField], created[quarantineExpiresField], now.Add(quarantineRetention))
	}
	if _, hasHold := created[quarantineHoldField]; hasHold {
		t.Fatalf("unexpected legal hold on unheld row: %#v", created[quarantineHoldField])
	}

	// FirstFlush=true must NOT take readless flushPlaceholder fast path; must preserve quarantine and zero ambient observations.
	row.ConversationID = target.ID
	row.ConversationVersion = target.Version
	row.Protection = target.Protection
	row.FirstFlush = true
	chunk := sessionResult(row, captureStart, "factory test audio")
	chunk.ReceivedAt = now.Add(-10 * time.Second)
	if err = writer.Flush(ctx, a, row, []session.Chunk{chunk}); err != nil {
		t.Fatal(err)
	}
	if len(observed) != 0 {
		t.Fatalf("quarantined capture emitted ambient observations: %v", observed)
	}
	afterFlush, err := ref.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	flushed := afterFlush.Data()
	if flushed[quarantineField] != true || flushed["home_hidden"] != true ||
		flushed["home_hidden_reason"] != quarantineReason || flushed["home_list_visible"] != false ||
		flushed["terminal_no_derived_effects"] != true || flushed["status"] != "completed" ||
		flushed["tile_state"] != "done" || flushed["v3_process_pending"] != false ||
		flushed["v3_unlocked"] != false || flushed["summary_due_at"] != nil ||
		flushed["summary_first_pending_at"] != nil {
		t.Fatalf("flush weakened quarantine fields: %#v", flushed)
	}

	// DiscardEmpty on empty quarantined placeholder keeps the legal evidence row (only clears session binding).
	emptyRow := session.Session{
		UID: testSessionOwner, ID: "bss_pre_empty",
		CaptureStart: captureStart, CaptureEnd: captureEnd, Revision: 1,
		Metadata: session.Metadata{UntrustedCapture: true, ClientDeviceID: deviceID},
	}
	emptyTarget, err := writer.Initialize(ctx, a, emptyRow)
	if err != nil {
		t.Fatal(err)
	}
	emptyRow.ConversationID = emptyTarget.ID
	if err = writer.DiscardEmpty(ctx, a, emptyRow); err != nil {
		t.Fatal(err)
	}
	if !db.Exists(t, "users/"+testSessionOwner+"/conversations/"+emptyTarget.ID) {
		t.Fatal("DiscardEmpty deleted quarantined legal evidence placeholder")
	}
}

func TestUntrustedPrePairingLegalHoldOmitsExpiryAndRespectsAnchorPrecedence(t *testing.T) {
	db := docstoretest.Open(t)
	ctx := t.Context()
	deviceID := "11:22:33:44:55:66"
	devicePaired := time.Date(2026, 12, 16, 12, 0, 0, 0, time.UTC)
	now := time.Date(2026, 12, 16, 13, 0, 0, 0, time.UTC)

	user := db.Raw.Collection("users").Doc(testSessionOwner)
	if _, err := user.Set(ctx, map[string]any{
		"data_protection_level":       "standard",
		"pre_pairing_quarantine_hold": true,
		"created_at":                  devicePaired.Add(-72 * time.Hour),
		"first_pairing_seen_at":       devicePaired.Add(-24 * time.Hour),
		"paired_pendants": map[string]any{
			hashDeviceKey(deviceID): map[string]any{"first_paired_at": devicePaired},
		},
	}); err != nil {
		t.Fatal(err)
	}

	writer := testSessionWriter(t, db, map[string]int{})
	writer.Clock = clock.Fixed{T: now}
	a := queuetest.Admitting(t, testSessionOwner)

	// Capture between first_pairing_seen_at and device-specific paired_pendants[hash]: device-specific anchor wins -> quarantine + legal hold.
	preRow := session.Session{
		UID: testSessionOwner, ID: "bss_hold_1",
		CaptureStart: float64(devicePaired.Add(-1 * time.Hour).Unix()),
		CaptureEnd:   float64(devicePaired.Add(-59 * time.Minute).Unix()),
		Revision:     1,
		Metadata:     session.Metadata{UntrustedCapture: true, ClientDeviceID: deviceID},
	}
	target, err := writer.Initialize(ctx, a, preRow)
	if err != nil {
		t.Fatal(err)
	}
	ref := user.Collection("conversations").Doc(target.ID)
	snap, err := ref.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	data := snap.Data()
	if data[quarantineField] != true || data[quarantineHoldField] != true {
		t.Fatalf("expected quarantine with hold, got %#v", data)
	}
	if _, hasExp := data[quarantineExpiresField]; hasExp {
		t.Fatalf("held row must omit %s, got %#v", quarantineExpiresField, data[quarantineExpiresField])
	}

	preRow.ConversationID = target.ID
	preRow.ConversationVersion = target.Version
	preRow.Protection = target.Protection
	preRow.FirstFlush = true
	if err = writer.Flush(ctx, a, preRow, []session.Chunk{sessionResult(preRow, preRow.CaptureStart, "held")}); err != nil {
		t.Fatal(err)
	}
	after, err := ref.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if _, hasExp := after.Data()[quarantineExpiresField]; hasExp || after.Data()[quarantineHoldField] != true {
		t.Fatalf("flush added expiry or dropped hold: %#v", after.Data())
	}

	// Capture within 15m skew margin BEFORE anchor (-10m) is NOT quarantined.
	postRow := session.Session{
		UID: testSessionOwner, ID: "bss_post_1",
		CaptureStart: float64(devicePaired.Add(-10 * time.Minute).Unix()),
		CaptureEnd:   float64(devicePaired.Add(-9 * time.Minute).Unix()),
		Revision:     1,
		Metadata:     session.Metadata{UntrustedCapture: true, ClientDeviceID: deviceID},
	}
	postTarget, err := writer.Initialize(ctx, a, postRow)
	if err != nil {
		t.Fatal(err)
	}
	postSnap, err := user.Collection("conversations").Doc(postTarget.ID).Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if isPrePairingQuarantined(postSnap.Data()) {
		t.Fatalf("capture inside skew margin must not quarantine: %#v", postSnap.Data())
	}
}

func TestNewUploadSyncSnapshot(t *testing.T) {
	ctx := t.Context()
	db := docstoretest.Open(t)
	user := db.Raw.Collection("users").Doc(testSessionOwner)
	writer := testSessionWriter(t, db, map[string]int{})
	a := queuetest.Admitting(t, testSessionOwner)
	const syncField = "private_cloud_sync_enabled"
	for _, tc := range []struct {
		name              string
		policy            map[string]any
		kind              session.Kind
		metadata          session.Metadata
		refused, snapshot bool
	}{
		{name: "default", policy: map[string]any{"data_protection_level": "enhanced"}, snapshot: true},
		{name: "enabled", policy: map[string]any{"data_protection_level": "standard", syncField: true}, snapshot: true},
		{name: "wal", policy: map[string]any{syncField: true}, kind: session.WAL},
		{name: "untrusted", policy: map[string]any{syncField: true}, metadata: session.Metadata{UntrustedCapture: true}},
		{name: "held", policy: map[string]any{syncField: true}, metadata: session.Metadata{HoldContent: "content"}},
		{name: "disabled", policy: map[string]any{syncField: false}, refused: true},
		{name: "malformed", policy: map[string]any{syncField: "true"}, refused: true},
		{name: "migrating", policy: map[string]any{"migration_status": "pending"}, refused: true},
		{name: "private", policy: map[string]any{"data_protection_level": "private"}, refused: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if _, err := user.Set(ctx, tc.policy); err != nil {
				t.Fatal(err)
			}
			kind, _ := tc.kind.Normalize()
			row := session.Session{UID: testSessionOwner, ID: "bss_" + tc.name, Kind: kind, Metadata: tc.metadata,
				CaptureStart: 100, CaptureEnd: 101, Revision: 1}
			target, err := writer.Initialize(ctx, a, row)
			if tc.refused {
				if !errors.Is(err, ErrPrivacy) {
					t.Fatalf("expected privacy refusal, got %v", err)
				}
				return
			}
			if err != nil {
				t.Fatal(err)
			}
			ref := user.Collection("conversations").Doc(row.ID)
			snap, err := ref.Get(ctx)
			if err != nil {
				t.Fatal(err)
			}
			fields := snap.Data()
			if !tc.snapshot {
				if _, ok := fields[syncField]; ok {
					t.Fatal("overrode policy for a separate capture path")
				}
				return
			}
			if fields[syncField] != true || fields["audio_files"] != nil {
				t.Fatalf("new upload sync = %v, audio_files = %v", fields[syncField], fields["audio_files"])
			}
			fields[syncField] = false
			if _, err := ref.Set(ctx, fields); err != nil {
				t.Fatal(err)
			}
			row.ConversationID, row.Protection, row.ConversationVersion = target.ID, target.Protection, target.Version
			row.FirstFlush = true
			for range 2 {
				if err := writer.Flush(ctx, a, row, []session.Chunk{sessionResult(row, 100, "speech")}); err != nil {
					t.Fatal(err)
				}
				row.FirstFlush = false
			}
			after, err := ref.Get(ctx)
			if err != nil || after.Data()[syncField] != false || after.Data()["has_content"] != true {
				t.Fatalf("lost opt-out or transcript on replay: %v", err)
			}
		})
	}
}
