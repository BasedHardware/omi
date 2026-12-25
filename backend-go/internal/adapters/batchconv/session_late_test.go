package batchconv

import (
	"encoding/json"
	"errors"
	"maps"
	"os"
	"strings"
	"testing"
	"time"

	"cloud.google.com/go/firestore"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	lateAge  = 72*60*60 + 1
	lateText = "We should move the planning meeting to Thursday because the venue is booked on Wednesday"
)

// spokenResult is a finished chunk whose words are spread evenly over its speech.
func spokenResult(t *testing.T, row session.Session, capture, seconds float64, text string) session.Chunk {
	t.Helper()
	spoken := strings.Fields(text)
	step := seconds / float64(len(spoken))
	words := make([]map[string]any, len(spoken))
	for i, word := range spoken {
		words[i] = map[string]any{"word": word, "timestamp": []float64{float64(i) * step, float64(i+1) * step}}
	}
	result, err := json.Marshal(map[string]any{"audio_seconds": seconds, "speech_seconds": seconds, "words": words,
		"diarization": map[string]any{"turns": []any{map[string]any{"start": 0, "end": seconds, "speaker": "SPEAKER_00"}}}})
	if err != nil {
		t.Fatal(err)
	}
	return session.Chunk{UID: row.UID, Key: session.IdempotencyKey(text), SessionID: row.ID, State: session.Complete,
		CaptureStart: capture, CaptureEnd: capture + seconds, SpeechSeconds: seconds, Result: result}
}

// openLate prepares an upload outside v3 whose first text lands age seconds after capture.
func openLate(t *testing.T, age int64, language string) *v3Bench {
	t.Helper()
	b := openV3(t)
	b.row.Metadata.V3, b.row.Metadata.Language, b.row.CaptureEnd = false, language, 110
	b.writer.Clock = clock.Fixed{T: time.Unix(100+age, 0).UTC()}
	return b
}

func homeCard(text string) map[string]any {
	return map[string]any{"id": "card", "recording": false, "status": "completed", "data_protection_level": "standard",
		"started_at": time.Unix(95, 0), "finished_at": time.Unix(120, 0),
		"structured":          map[string]any{"title": "A card", "overview": "Notes"},
		"transcript_segments": []any{map[string]any{"id": "c", "text": text, "start": 5.0, "end": 14.0}}}
}

func storedField(row map[string]any, path string) any {
	base, nested, ok := strings.Cut(path, ".")
	if !ok {
		return row[base]
	}
	return asMap(row[base])[nested]
}

// backend/tests/unit/test_go_late_uploads.py reads the same rows with Python's Home rule.
func TestLateUploadStoresTheRowHomeReads(t *testing.T) {
	raw, err := os.ReadFile("../../../../backend/tests/fixtures/go_late_upload_rows.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases map[string]struct {
		Age      int64          `json:"age_seconds"`
		Trust    string         `json:"capture_time_trust"`
		Language string         `json:"language"`
		Text     string         `json:"text"`
		Seconds  float64        `json:"speech_seconds"`
		Card     string         `json:"card_text"`
		Row      map[string]any `json:"row"`
	}
	if err = json.Unmarshal(raw, &cases); err != nil || len(cases) != 9 {
		t.Fatalf("fixture: %v %v", cases, err)
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			b := openLate(t, tc.Age, tc.Language)
			b.row.Metadata.UntrustedCapture = tc.Trust == "untrusted"
			b.initialize(t)
			if tc.Card != "" {
				b.set(t, "card", homeCard(tc.Card))
			}
			before := b.fields(t, "session")
			b.flush(t, spokenResult(t, b.row, 100, tc.Seconds, tc.Text))
			got := b.fields(t, "session")
			for field, want := range tc.Row {
				if !sameJSON(t, storedField(got, field), want) {
					t.Errorf("%s = %#v, want %#v", field, storedField(got, field), want)
				}
			}
			for _, field := range []string{"home_sort_at", "home_started_at", "started_at", "created_at", "home_list_visible"} {
				if !sameJSON(t, got[field], before[field]) {
					t.Errorf("the row moved in the list: %s %v -> %v", field, before[field], got[field])
				}
			}
			if len(b.wakes) != 0 || got["v3_pending"] != nil {
				t.Errorf("a late upload owes a builder pass: %v", b.wakes)
			}
		})
	}
}

func TestLateUploadIsShownOnceItSaysEnough(t *testing.T) {
	b := openLate(t, lateAge, "en")
	b.initialize(t)
	first := spokenResult(t, b.row, 100, 2, "Hello there")
	b.flush(t, first)
	if got := b.fields(t, "session"); storedField(got, "structured.title_provenance") != "server_minimum" {
		t.Fatalf("a short start is shown: %v", got["structured"])
	}
	b.row.Revision, b.row.FirstFlush = 2, false
	b.flush(t, first, spokenResult(t, b.row, 103, 6, lateText))
	got := b.fields(t, "session")
	if storedField(got, "structured.title_provenance") != "historical_minimum" || got["summary_due_at"] != nil {
		t.Fatalf("the grown recording stays hidden: %v", got)
	}
}

func TestUploadThatCrosses72HoursIsMarked(t *testing.T) {
	b := openLate(t, lateAge-3600, "en")
	b.initialize(t)
	words := spokenResult(t, b.row, 100, 6, lateText)
	b.flush(t, words)
	if got := b.fields(t, "session"); got["processing_tier"] != nil || got["summary_due_at"] == nil {
		t.Fatalf("a recording under 72 hours old lost its summary: %v", got)
	}
	b.writer.Clock = clock.Fixed{T: time.Unix(100+lateAge, 0).UTC()}
	b.row.Revision, b.row.FirstFlush = 2, false
	b.flush(t, words, spokenResult(t, b.row, 107, 2, "And one more thing"))
	got := b.fields(t, "session")
	if got["processing_tier"] != "historical" || got["summary_due_at"] != nil ||
		storedField(got, "structured.title_provenance") != "historical_minimum" {
		t.Fatalf("late words left the row waiting: %v", got)
	}
}

func TestLateUploadLeavesOwnedRowsAlone(t *testing.T) {
	for name, edit := range map[string]map[string]any{
		"processing again": {"status": "processing"},
		"has notes": {"summary_output_present": true, "structured": map[string]any{
			"title": "Meeting", "title_provenance": "server_minimum", "overview": "Notes"}},
		"real title":    {"structured": map[string]any{"title": "Meeting"}},
		"other refusal": {"summary_blocked_reason": "blocked_byok"},
	} {
		t.Run(name, func(t *testing.T) {
			b := openLate(t, lateAge-3600, "en")
			b.initialize(t)
			words := spokenResult(t, b.row, 100, 6, lateText)
			b.flush(t, words)
			row := b.fields(t, "session")
			maps.Copy(row, edit)
			b.set(t, "session", row)
			b.writer.Clock = clock.Fixed{T: time.Unix(100+lateAge, 0).UTC()}
			b.row.Revision, b.row.FirstFlush = 2, false
			b.flush(t, words, spokenResult(t, b.row, 107, 2, "And one more thing"))
			got := b.fields(t, "session")
			if got["processing_tier"] != nil || !sameJSON(t, got["structured"], row["structured"]) || got["status"] != row["status"] {
				t.Fatalf("an owned row was marked: %v", got)
			}
		})
	}
}

func TestLateUploadKeepsWhatTheOwnerDid(t *testing.T) {
	for name, tc := range map[string]struct {
		edit       map[string]any
		provenance string
		title      string
	}{
		"titled":    {map[string]any{"user_title": "Mine"}, "server_minimum", ""},
		"discarded": {map[string]any{"discarded": true}, "server_minimum", ""},
		"locked":    {map[string]any{"is_locked": true}, "historical_minimum", ""},
		"plain":     {nil, "historical_minimum", "We should move the planning meeting to Thursday because the"},
	} {
		t.Run(name, func(t *testing.T) {
			b := openLate(t, lateAge, "en")
			b.initialize(t)
			row := b.fields(t, "session")
			maps.Copy(row, tc.edit)
			b.set(t, "session", row)
			b.flush(t, spokenResult(t, b.row, 100, 6, lateText))
			got := b.fields(t, "session")
			if got["processing_tier"] != "historical" || storedField(got, "structured.title_provenance") != tc.provenance {
				t.Fatalf("row: %v", got)
			}
			for field, want := range tc.edit {
				if got[field] != want {
					t.Errorf("%s = %v, want %v", field, got[field], want)
				}
			}
			if tc.provenance != "historical_minimum" {
				if !sameJSON(t, got["home_display"], row["home_display"]) {
					t.Error("the owner's Home title was rewritten")
				}
				return
			}
			sealed := value[string](got, "home_display")
			opened, err := b.writer.Codec.Open(testSessionOwner, sealed)
			if err != nil {
				t.Fatal(err)
			}
			var display map[string]any
			if err = json.Unmarshal(opened, &display); err != nil || display["title"] != tc.title {
				t.Fatalf("Home title %v, want %q (%v)", display["title"], tc.title, err)
			}
		})
	}
}

// Only a card that Home keeps showing may hide a late recording.
func TestLateUploadIsShownBesideRowsHomeHides(t *testing.T) {
	for name, edit := range map[string]map[string]any{
		"deleted":         {"deleted": true},
		"discarded":       {"discarded": true},
		"hidden":          {"home_hidden": true},
		"v3 source":       {"recording": true},
		"processing":      {"status": "processing"},
		"stand-in":        {"structured": map[string]any{"title": "Recording", "title_provenance": "server_minimum"}},
		"unreadable":      {"transcript_segments": "not sealed"},
		"earlier":         {"started_at": time.Unix(50, 0), "finished_at": time.Unix(60, 0)},
		"other time":      {"started_at": time.Unix(75, 0)},
		"later than this": {"started_at": time.Unix(111, 0)},
	} {
		t.Run(name, func(t *testing.T) {
			b := openLate(t, lateAge, "en")
			b.initialize(t)
			card := homeCard(lateText)
			maps.Copy(card, edit)
			b.set(t, "card", card)
			b.flush(t, spokenResult(t, b.row, 100, 6, lateText))
			if got := b.fields(t, "session"); storedField(got, "structured.title_provenance") != "historical_minimum" {
				t.Fatalf("a row Home hides hid the only copy: %v", got["structured"])
			}
		})
	}
}

// backend/tests/unit/test_go_late_uploads.py checks the same table against historical_tier.applies.
func TestLateRuleAnswersAsPythonDoes(t *testing.T) {
	raw, err := os.ReadFile("../../../../backend/tests/fixtures/historical_age_cases.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases map[string]struct {
		Start *float64 `json:"start"`
		Now   float64  `json:"now"`
		Trust any      `json:"trust"`
		Want  bool     `json:"historical"`
	}
	if err = json.Unmarshal(raw, &cases); err != nil || len(cases) != 10 {
		t.Fatalf("fixture: %v %v", cases, err)
	}
	for name, tc := range cases {
		var start time.Time
		if tc.Start != nil {
			start = partTime(*tc.Start)
		}
		if got := rules.LateSession(map[string]any{"capture_time_trust": tc.Trust}, start, partTime(tc.Now)); got != tc.Want {
			t.Errorf("%s: got %v, want %v", name, got, tc.Want)
		}
	}
}

func TestLateUploadNeverTouchesADeletedOrMergedRow(t *testing.T) {
	for name, edit := range map[string]map[string]any{
		"removed": nil,
		"deleted": {"deleted": true},
		"merged":  {"sync_merged_into": "other"},
	} {
		t.Run(name, func(t *testing.T) {
			b := openLate(t, lateAge, "en")
			b.initialize(t)
			ref := b.Raw.Collection("users").Doc(testSessionOwner).Collection("conversations").Doc("session")
			var before map[string]any
			if edit == nil {
				if _, err := ref.Delete(t.Context()); err != nil {
					t.Fatal(err)
				}
			} else {
				before = b.fields(t, "session")
				maps.Copy(before, edit)
				b.set(t, "session", before)
			}
			err := b.writer.Flush(t.Context(), b.a, b.row, []session.Chunk{spokenResult(t, b.row, 100, 6, lateText)})
			if err == nil {
				t.Fatal("a late upload was published")
			}
			if edit == nil {
				if b.Exists(t, "users/"+testSessionOwner+"/conversations/session") || !errors.Is(err, session.ErrDeleted) {
					t.Fatalf("the removed row came back: %v", err)
				}
				return
			}
			if got := b.fields(t, "session"); !sameJSON(t, got, before) {
				t.Fatalf("the row was written: %v", got)
			}
		})
	}
}

// The owner's deletion arrives after the late flush has read the row and before it writes.
func TestLateUploadLosesToADeletionBetweenReadAndWrite(t *testing.T) {
	for name, remove := range map[string]func(*firestore.DocumentRef) error{
		"removed": func(ref *firestore.DocumentRef) error { _, err := ref.Delete(t.Context()); return err },
		"deleted": func(ref *firestore.DocumentRef) error {
			_, err := ref.Update(t.Context(), []firestore.Update{{Path: "deleted", Value: true}})
			return err
		},
	} {
		t.Run(name, func(t *testing.T) {
			b := openLate(t, lateAge, "en")
			b.initialize(t)
			ref := b.Raw.Collection("users").Doc(testSessionOwner).Collection("conversations").Doc("session")
			deletion := make(chan error, 1)
			attempts := 0
			b.writer.Count = func(path, op string, _ int) {
				if path != "flush" || op != "write" {
					return
				}
				if attempts++; attempts == 1 {
					go func() { deletion <- remove(ref) }()
					time.Sleep(200 * time.Millisecond) // It may finish now, or wait for the flush.
				}
			}
			err := b.writer.Flush(t.Context(), b.a, b.row, []session.Chunk{spokenResult(t, b.row, 100, 6, lateText)})
			if attempts == 0 {
				t.Fatalf("the flush never reached its write: %v", err)
			}
			if failed := <-deletion; failed != nil {
				t.Fatal(failed)
			}
			if name == "removed" {
				if b.Exists(t, "users/"+testSessionOwner+"/conversations/session") {
					t.Fatalf("the flush (%v) brought the row back", err)
				}
			} else if b.fields(t, "session")["deleted"] != true {
				t.Fatalf("the flush (%v) undid the deletion", err)
			}
		})
	}
}
