package batchconv

import (
	"bytes"
	"context"
	"encoding/json"
	"maps"
	"os"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type v3Bench struct {
	docstoretest.Bench
	writer SessionWriter
	a      queue.Admitting
	row    session.Session
	wakes  []int64
}

func openV3(t *testing.T) *v3Bench {
	t.Helper()
	b := &v3Bench{Bench: docstoretest.Open(t), a: queuetest.Admitting(t, testSessionOwner)}
	if _, err := b.Raw.Collection("users").Doc(testSessionOwner).Set(t.Context(), map[string]any{"data_protection_level": "standard"}); err != nil {
		t.Fatal(err)
	}
	b.writer = testSessionWriter(t, b.Bench, map[string]int{})
	b.writer.WakeV3 = func(_ context.Context, _ queue.Admitting, row session.Session) {
		b.wakes = append(b.wakes, row.Revision)
	}
	b.row = session.Session{UID: testSessionOwner, ID: "session", CaptureStart: 100, CaptureEnd: 101, Revision: 1}
	b.row.Metadata = session.Metadata{Source: "omi", ClientDeviceID: "ios_01234567", V3: true}
	return b
}

func (b *v3Bench) initialize(t *testing.T) session.Conversation {
	t.Helper()
	if b.row.MatchesDevice() { // The store saves the match before the first write.
		live, err := b.writer.MatchDevice(t.Context(), b.a, b.row)
		if err != nil {
			t.Fatal(err)
		}
		b.row.DeviceTarget = &live
	}
	target, err := b.writer.Initialize(t.Context(), b.a, b.row)
	if err != nil {
		t.Fatal(err)
	}
	b.row.ConversationID, b.row.Live, b.row.Protection = target.ID, target.Live, target.Protection
	b.row.ConversationVersion, b.row.FirstFlush = target.Version, true
	return target
}

func (b *v3Bench) flush(t *testing.T, chunks ...session.Chunk) {
	t.Helper()
	if err := b.writer.Flush(t.Context(), b.a, b.row, chunks); err != nil {
		t.Fatal(err)
	}
}

func (b *v3Bench) fields(t *testing.T, id string) map[string]any {
	t.Helper()
	snap, err := b.Raw.Collection("users").Doc(testSessionOwner).Collection("conversations").Doc(id).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return snap.Data()
}

// sameJSON compares a stored field with the shared fixture, which both writers read as JSON.
func sameJSON(t *testing.T, got, want any) bool {
	t.Helper()
	a, err := json.Marshal(got)
	if err != nil {
		t.Fatal(err)
	}
	b, err := json.Marshal(want)
	if err != nil {
		t.Fatal(err)
	}
	return bytes.Equal(a, b)
}

func (b *v3Bench) set(t *testing.T, id string, fields map[string]any) {
	t.Helper()
	if _, err := b.Raw.Collection("users").Doc(testSessionOwner).Collection("conversations").Doc(id).Set(t.Context(), fields); err != nil {
		t.Fatal(err)
	}
}

func liveRecording(start int64) map[string]any {
	return map[string]any{"id": "live", "recording": true, "status": "completed", "client_device_id": "ios_01234567",
		"data_protection_level": "standard", "started_at": time.Unix(start, 0), "finished_at": time.Unix(start+3, 0)}
}

// backend/tests/unit/test_go_v3_uploads.py checks the same rows against Python's projection.
func TestV3UploadStoresTheRowPythonStores(t *testing.T) {
	raw, err := os.ReadFile("../../../../backend/tests/fixtures/go_v3_upload_rows.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases map[string]struct {
		Age   int64          `json:"age_seconds"`
		Trust string         `json:"capture_time_trust"`
		Row   map[string]any `json:"row"`
	}
	if err = json.Unmarshal(raw, &cases); err != nil || len(cases) != 3 {
		t.Fatalf("fixture: %v %v", cases, err)
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			b := openV3(t)
			now := time.Unix(100+tc.Age, 0).UTC()
			b.writer.Clock = clock.Fixed{T: now}
			b.row.Metadata.UntrustedCapture = tc.Trust == "untrusted"
			b.initialize(t)

			empty := b.fields(t, "session")
			if empty["recording"] != true || empty["status"] != "completed" || empty["home_list_visible"] != false ||
				empty["terminal_no_derived_effects"] != true || empty["sync_live_target"] != false {
				t.Fatalf("placeholder: %v", empty)
			}
			for _, owed := range []string{"v3_pending", "v3_pending_since", "v3_speech_landed_at", "summary_due_at"} {
				if empty[owed] != nil {
					t.Fatalf("a row without words owes %s: %v", owed, empty[owed])
				}
			}

			b.flush(t, sessionResult(b.row, 100, "speech"))
			got := b.fields(t, "session")
			for field, want := range tc.Row {
				if !sameJSON(t, got[field], want) {
					t.Errorf("%s = %#v, Python stores %#v", field, got[field], want)
				}
			}
			if got["recorded_start"] != got["started_at"] || got["recorded_end"] != got["finished_at"] ||
				got["v3_pending_since"] != now || got["v3_speech_landed_at"] != now || got["arrival_at"] == nil {
				t.Errorf("builder clock: %v", got)
			}
			if got["home_list_visible"] != false || got["summary_first_pending_at"] != nil {
				t.Errorf("a v3 source took Home's fields: %v", got)
			}
		})
	}
}

func TestV3PublicationWakesTheBuilderOncePerRevision(t *testing.T) {
	b := openV3(t)
	b.initialize(t)
	b.flush(t) // no words yet
	if b.fields(t, "session")["v3_pending"] != nil || len(b.wakes) != 0 {
		t.Fatal("an empty publication woke the builder")
	}
	words := sessionResult(b.row, 100, "speech")
	b.row.Revision = 2
	b.flush(t, words)
	// The builder settles the row, then the same publication repeats and later words land.
	settled := b.fields(t, "session")
	settled["v3_pending"], settled["v3_pending_since"] = false, nil
	b.set(t, "session", settled)
	b.flush(t, words)
	if b.fields(t, "session")["v3_pending"] != false {
		t.Fatal("a repeated publication owes another builder pass")
	}
	b.row.Revision = 3
	b.writer.Clock = clock.Fixed{T: time.Unix(300, 0)}
	b.flush(t, words, sessionResult(b.row, 102, "later"))
	got := b.fields(t, "session")
	if got["v3_pending"] != true || got["v3_speech_landed_at"] != time.Unix(300, 0).UTC() || !slices.Equal(b.wakes, []int64{2, 3}) {
		t.Fatalf("late words: pending=%v wakes=%v", got["v3_pending"], b.wakes)
	}
}

func TestUploadOntoALiveRecordingOwesABuilderPass(t *testing.T) {
	for name, tc := range map[string]struct {
		edit   map[string]any
		target any
	}{
		"live":            {target: true},
		"another upload":  {edit: map[string]any{"sync_live_target": false, "sync_content_revision": 2}, target: false},
		"marked live row": {edit: map[string]any{"sync_live_target": true, "sync_content_revision": 2}, target: true},
	} {
		t.Run(name, func(t *testing.T) {
			b := openV3(t)
			b.row.Metadata.V3 = false // the live row decides, not the upload's verdict
			live := liveRecording(100)
			maps.Copy(live, tc.edit)
			b.set(t, "live", live)
			if target := b.initialize(t); target.ID != "live" || !target.Live {
				t.Fatalf("target: %+v", target)
			}
			b.flush(t, sessionResult(b.row, 100, "speech"))
			got := b.fields(t, "live")
			if got["v3_pending"] != true || got["v3_speech_landed_at"] == nil || got["sync_live_target"] != tc.target || len(b.wakes) != 1 {
				t.Fatalf("live row: %v wakes=%v", got, b.wakes)
			}
			if got["summary_due_at"] != nil || got["processing_tier"] != nil {
				t.Fatalf("live row took fields it does not own: %v", got)
			}
		})
	}
}

func TestLiveLookupLooksPastStampedUploads(t *testing.T) {
	b := openV3(t)
	b.set(t, "live", liveRecording(98))
	for _, id := range []string{"earlier-1", "earlier-2"} {
		upload := liveRecording(99)
		upload["id"], upload[sessionBinding] = id, id
		b.set(t, id, upload)
	}
	if target := b.initialize(t); target.ID != "live" || !target.Live {
		t.Fatalf("target: %+v, want the live recording", target)
	}
}

func TestUploadWithoutTheVerdictKeepsTodaysRow(t *testing.T) {
	b := openV3(t)
	b.row.Metadata.V3 = false
	b.initialize(t)
	if got := b.fields(t, "session"); got["recording"] != false || got["status"] != "processing" {
		t.Fatalf("placeholder: %v", got)
	}
	b.flush(t, sessionResult(b.row, 100, "speech"))
	got := b.fields(t, "session")
	if got["home_list_visible"] != true || got["summary_due_at"] == nil || len(b.wakes) != 0 {
		t.Fatalf("published row: %v wakes=%v", got, b.wakes)
	}
	for _, field := range []string{"v3_pending", "v3_speech_landed_at", "clock", "recorded_start"} {
		if _, set := got[field]; set {
			t.Errorf("%s set without the verdict", field)
		}
	}
}

func TestDiscardEmptyRemovesAStampedPlaceholder(t *testing.T) {
	for name, tc := range map[string]struct {
		edit    map[string]any
		deleted bool
	}{
		"empty":    {deleted: true},
		"titled":   {edit: map[string]any{"user_title": "Mine"}},
		"has text": {edit: map[string]any{"has_content": true}},
	} {
		t.Run(name, func(t *testing.T) {
			b := openV3(t)
			b.initialize(t)
			got := b.fields(t, "session")
			maps.Copy(got, tc.edit)
			b.set(t, "session", got)
			if err := b.writer.DiscardEmpty(t.Context(), b.a, b.row); err != nil {
				t.Fatal(err)
			}
			if exists := b.Exists(t, "users/"+testSessionOwner+"/conversations/session"); exists == tc.deleted {
				t.Fatalf("exists = %t, want deleted %t", exists, tc.deleted)
			}
		})
	}
}

func TestEstimatedCaptureKeepsTextAndChecksPairing(t *testing.T) {
	for _, tc := range []struct {
		name   string
		paired int64
		held   bool
	}{
		{"paired long ago", 1704067200, false},
		{"before pairing", 1800003600, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			b := openV3(t)
			b.row.CaptureStart, b.row.CaptureEnd = 1800000000, 1800000001
			b.row.Metadata.V3 = false
			if err := json.Unmarshal([]byte(`{"estimated_capture":true}`), &b.row.Metadata); err != nil || !b.row.MatchesDevice() {
				t.Fatalf("estimate changed device matching: %v", err)
			}
			if _, err := b.Raw.Collection("users").Doc(testSessionOwner).Set(t.Context(), map[string]any{
				"data_protection_level": "standard", "first_device_paired_at": time.Unix(tc.paired, 0),
			}); err != nil {
				t.Fatal(err)
			}
			target := b.initialize(t)
			fields := b.fields(t, target.ID)
			if target.ID != b.row.ID || fields["capture_time_trust"] != "untrusted" || isPrePairingQuarantined(fields) != tc.held {
				t.Fatalf("placeholder trust %v held %v", fields["capture_time_trust"], isPrePairingQuarantined(fields))
			}
			b.flush(t, sessionResult(b.row, b.row.CaptureStart, "speech"))
			fields = b.fields(t, target.ID)
			if fields["home_list_visible"] != !tc.held || isPrePairingQuarantined(fields) != tc.held || !value[time.Time](fields, "started_at").Equal(time.Unix(1800000000, 0)) {
				t.Fatal("unexpected visibility or placement")
			}
			logical, err := decode(b.writer.Codec, b.row.UID, fields)
			segments := asSegments(logical[transcriptField])
			if err != nil || len(segments) != 1 || value[string](asMap(segments[0]), "text") != "Speech" {
				t.Fatalf("transcript changed: %v", err)
			}
		})
	}
}

func TestEstimatedCaptureArrivingAfterPlaceholder(t *testing.T) {
	b := openV3(t)
	b.initialize(t)
	b.row.Metadata.EstimatedCapture = true
	b.flush(t, sessionResult(b.row, 100, "speech"))
	if b.fields(t, b.row.ID)["capture_time_trust"] != "untrusted" {
		t.Fatal("later estimate lost at publication")
	}
}
