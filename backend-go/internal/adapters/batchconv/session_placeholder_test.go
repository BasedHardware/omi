package batchconv

import (
	"encoding/json"
	"errors"
	"maps"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// sweptPlaceholder is what the crash sweep writes on a placeholder with no text.
// backend/tests/unit/test_go_upload_facts.py checks it against the sweep.
var sweptPlaceholder = map[string]any{"status": "completed", "discarded": false, "relevance_decision": map[string]any{
	"verdict": "keep", "decided_by": "policy", "reason": "orphan_terminal_default", "trigger": "orphan_terminal"}}

func TestFirstTextCompletesThisSessionsPlaceholder(t *testing.T) {
	const due = 200.0 + 72*3600
	for name, tc := range map[string]struct {
		level string
		blind bool
		edit  map[string]any
		due   any
	}{
		"blind write":            {level: "standard", blind: true, due: due},
		"transaction":            {level: "standard", due: due},
		"enhanced":               {level: "enhanced", due: due},
		"closed by the sweep":    {level: "standard", edit: sweptPlaceholder, due: due},
		"titled by the user":     {level: "standard", edit: map[string]any{"user_title": "Mine"}},
		"discarded by the user":  {level: "standard", edit: map[string]any{"discarded": true}},
		"starred while it waits": {level: "standard", edit: map[string]any{"starred": true}, due: due},
	} {
		t.Run(name, func(t *testing.T) {
			db := docstoretest.Open(t)
			ctx := t.Context()
			user := db.Raw.Collection("users").Doc(testSessionOwner)
			if _, err := user.Set(ctx, map[string]any{"data_protection_level": tc.level}); err != nil {
				t.Fatal(err)
			}
			writer := testSessionWriter(t, db, map[string]int{})
			a := queuetest.Admitting(t, testSessionOwner)
			at := time.Unix(100, 0).UTC()
			row := session.Session{UID: testSessionOwner, ID: "session", CaptureStart: 100, CaptureEnd: 101, Revision: 1}
			row.Metadata = session.Metadata{ClientPlatform: "android", Geolocation: &session.Geolocation{Latitude: 1, Longitude: 2, CapturedAt: &at}}
			target, err := writer.Initialize(ctx, a, row)
			if err != nil {
				t.Fatal(err)
			}
			row.ConversationID, row.Protection, row.ConversationVersion, row.FirstFlush = target.ID, target.Protection, target.Version, tc.blind
			ref := user.Collection("conversations").Doc(target.ID)
			fields := func() map[string]any {
				t.Helper()
				snap, readErr := ref.Get(ctx)
				if readErr != nil {
					t.Fatal(readErr)
				}
				return snap.Data()
			}
			set := func(edit map[string]any) {
				t.Helper()
				got := fields()
				maps.Copy(got, edit)
				if _, setErr := ref.Set(ctx, got); setErr != nil {
					t.Fatal(setErr)
				}
			}
			got := fields()
			place := asMap(got["geolocation"])
			if got["status"] != "processing" || got["summary_due_at"] != nil || got["client_platform"] != "android" ||
				place["latitude"] != 1.0 || place["longitude"] != 2.0 || place["captured_at"] != at || len(place) != 9 {
				t.Fatalf("placeholder: %v", got)
			}
			if got["private_cloud_sync_enabled"] != true {
				t.Fatal("without the cloud sync flag Python never looks for the owner's voice")
			}
			if tc.edit != nil {
				set(tc.edit)
			}
			chunks := []session.Chunk{sessionResult(row, 100, "speech")}
			if err = writer.Flush(ctx, a, row, chunks); err != nil {
				t.Fatal(err)
			}
			if got = fields(); got["status"] != "completed" || got["summary_due_at"] != tc.due {
				t.Fatalf("first text: status=%v due=%v, want due %v", got["status"], got["summary_due_at"], tc.due)
			}
			// A reprocess or a summary owns the row now. Later text must not touch either.
			set(map[string]any{"status": "processing", "summary_due_at": nil})
			row.Revision, row.FirstFlush = 2, false
			if err = writer.Flush(ctx, a, row, chunks); err != nil {
				t.Fatal(err)
			}
			if got = fields(); got["status"] != "processing" || got["summary_due_at"] != nil {
				t.Fatalf("later text: status=%v due=%v", got["status"], got["summary_due_at"])
			}
		})
	}
}

// An upload older than Python's enrichment age gate gets no automatic notes. The row must say so
// itself, or Home folds its speech away as noise and never offers the summary on open.
// backend/tests/unit/test_go_upload_facts.py checks the same row against Python's writer and Home.
func TestFirstTextOfAnOldUploadIsStoredHistorical(t *testing.T) {
	raw, err := os.ReadFile("../../../../backend/tests/fixtures/go_old_upload_row.json")
	if err != nil {
		t.Fatal(err)
	}
	var want map[string]any
	if err = json.Unmarshal(raw, &want); err != nil || len(want) == 0 {
		t.Fatalf("fixture: %v %v", want, err)
	}
	for name, tc := range map[string]struct {
		level     string
		age       time.Duration
		edit      map[string]any
		untrusted bool
		tier      any
		title     string
	}{
		"just inside the window": {age: 72 * time.Hour, title: "Recording · 12:01 AM"},
		"past the window":        {age: 72*time.Hour + time.Second, tier: "historical", title: "We agreed to ship the report on Friday."},
		"enhanced":               {level: "enhanced", age: 96 * time.Hour, tier: "historical", title: "We agreed to ship the report on Friday."},
		"closed by the sweep":    {age: 96 * time.Hour, edit: sweptPlaceholder, tier: "historical", title: "We agreed to ship the report on Friday."},
		"titled by the user": {age: 96 * time.Hour, edit: map[string]any{"user_title": "Mine"}, tier: "historical",
			title: "Recording · 12:01 AM"},
		"clock proves no age": {age: 96 * time.Hour, untrusted: true, title: "Recording · 12:01 AM"},
	} {
		t.Run(name, func(t *testing.T) {
			b := openV3(t)
			if tc.level != "" {
				if _, err := b.Raw.Collection("users").Doc(testSessionOwner).Set(t.Context(), map[string]any{"data_protection_level": tc.level}); err != nil {
					t.Fatal(err)
				}
			}
			b.row.Metadata = session.Metadata{Source: "friend", UntrustedCapture: tc.untrusted}
			b.writer.Clock = clock.Fixed{T: time.Unix(100, 0).Add(tc.age)}
			b.initialize(t)
			if tc.edit != nil {
				edited := b.fields(t, "session")
				maps.Copy(edited, tc.edit)
				b.set(t, "session", edited)
			}
			words := sessionResult(b.row, 100, "We agreed to ship the report on Friday. Then lunch.")
			b.flush(t, words)
			got := b.fields(t, "session")
			structured := asMap(got["structured"])
			if got["status"] != "completed" || got["processing_tier"] != tc.tier || structured["title"] != tc.title {
				t.Fatalf("status=%v tier=%v structured=%v", got["status"], got["processing_tier"], structured)
			}
			if (got["summary_due_at"] == nil) != (tc.tier != nil) {
				t.Fatalf("summary debt %v on tier %v", got["summary_due_at"], tc.tier)
			}
			if tc.tier == nil || got["user_title"] != nil {
				return
			}
			for field, value := range want {
				stored := got[field]
				if field == "title_provenance" {
					stored = structured[field]
				}
				if !sameJSON(t, stored, value) {
					t.Errorf("%s = %#v, Python stores %#v", field, stored, value)
				}
			}
			// Later audio keeps the settled row.
			b.row.Revision, b.row.FirstFlush = 2, false
			b.flush(t, words, sessionResult(b.row, 102, "later"))
			if got = b.fields(t, "session"); got["processing_tier"] != "historical" || got["summary_due_at"] != nil {
				t.Fatalf("later text: %v", got)
			}
		})
	}
}

// openOldUpload prepares an upload whose first text lands past the enrichment age gate.
func openOldUpload(t *testing.T) *v3Bench {
	t.Helper()
	b := openV3(t)
	b.row.Metadata.V3 = false
	b.writer.Clock = clock.Fixed{T: time.Unix(100, 0).Add(96 * time.Hour)}
	b.initialize(t)
	return b
}

func TestAnOldUploadNeverTouchesADeletedOrMergedRow(t *testing.T) {
	for name, edit := range map[string]map[string]any{
		"removed": nil,
		"deleted": {"deleted": true},
		"merged":  {"sync_merged_into": "other"},
	} {
		t.Run(name, func(t *testing.T) {
			b := openOldUpload(t)
			before := b.fields(t, "session")
			if edit == nil {
				if _, err := b.Raw.Collection("users").Doc(testSessionOwner).Collection("conversations").Doc("session").Delete(t.Context()); err != nil {
					t.Fatal(err)
				}
			} else {
				maps.Copy(before, edit)
				b.set(t, "session", before)
			}
			err := b.writer.Flush(t.Context(), b.a, b.row, []session.Chunk{sessionResult(b.row, 100, "hello")})
			if err == nil {
				t.Fatal("an old upload was published")
			}
			if edit == nil {
				if b.Exists(t, "users/"+testSessionOwner+"/conversations/session") || !errors.Is(err, session.ErrDeleted) {
					t.Fatalf("the removed row came back: %v", err)
				}
			} else if got := b.fields(t, "session"); !sameJSON(t, got, before) {
				t.Fatalf("the row was written: %v", got)
			}
		})
	}
}

// The owner's deletion arrives after the flush has read the row and before it writes.
func TestAnOldUploadLosesToADeletionBetweenReadAndWrite(t *testing.T) {
	b := openOldUpload(t)
	ref := b.Raw.Collection("users").Doc(testSessionOwner).Collection("conversations").Doc("session")
	deletion := make(chan error, 1)
	attempts := 0
	b.writer.Count = func(path, op string, _ int) {
		if path != "flush" || op != "write" {
			return
		}
		if attempts++; attempts == 1 {
			go func() { _, err := ref.Delete(t.Context()); deletion <- err }()
			time.Sleep(200 * time.Millisecond) // It may finish now, or wait for the flush.
		}
	}
	err := b.writer.Flush(t.Context(), b.a, b.row, []session.Chunk{sessionResult(b.row, 100, "hello")})
	if attempts == 0 {
		t.Fatalf("the flush never reached its write: %v", err)
	}
	if failed := <-deletion; failed != nil {
		t.Fatal(failed)
	}
	if b.Exists(t, "users/"+testSessionOwner+"/conversations/session") {
		t.Fatalf("the flush (%v) brought the row back", err)
	}
}

func TestDiscardEmptyRemovesAPlaceholderTheSweepClosed(t *testing.T) {
	for name, tc := range map[string]struct {
		edit    map[string]any
		deleted bool
	}{
		"untouched":           {deleted: true},
		"closed by the sweep": {edit: sweptPlaceholder, deleted: true},
		"swept then titled":   {edit: map[string]any{"user_title": "Mine"}},
		"swept then starred":  {edit: map[string]any{"starred": true}},
		"completed otherwise": {edit: map[string]any{"relevance_decision": nil}},
		"has text":            {edit: map[string]any{"has_content": true}},
	} {
		t.Run(name, func(t *testing.T) {
			db := docstoretest.Open(t)
			ctx := t.Context()
			user := db.Raw.Collection("users").Doc(testSessionOwner)
			if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
				t.Fatal(err)
			}
			writer := testSessionWriter(t, db, map[string]int{})
			a := queuetest.Admitting(t, testSessionOwner)
			row := session.Session{UID: testSessionOwner, ID: "session", CaptureStart: 100, CaptureEnd: 101, Revision: 1}
			target, err := writer.Initialize(ctx, a, row)
			if err != nil {
				t.Fatal(err)
			}
			row.ConversationID = target.ID
			ref := user.Collection("conversations").Doc(target.ID)
			if tc.edit != nil {
				snap, readErr := ref.Get(ctx)
				if readErr != nil {
					t.Fatal(readErr)
				}
				got := snap.Data()
				maps.Copy(got, sweptPlaceholder)
				maps.Copy(got, tc.edit)
				if _, err = ref.Set(ctx, got); err != nil {
					t.Fatal(err)
				}
			}
			if err = writer.DiscardEmpty(ctx, a, row); err != nil {
				t.Fatal(err)
			}
			if exists := db.Exists(t, "users/"+testSessionOwner+"/conversations/"+target.ID); exists == tc.deleted {
				t.Fatalf("placeholder exists = %t, want deleted %t", exists, tc.deleted)
			}
		})
	}
}

func TestLaterWordsKeepFirstArrival(t *testing.T) {
	b := openV3(t)
	b.row.Metadata.V3 = false
	b.initialize(t)
	before := b.fields(t, b.row.ConversationID)["arrival_at"]
	one := b.words(t, 100, "first", 1, nil)
	b.publish(t, 1, 300, one)
	b.row.CaptureEnd = 103
	got := b.publish(t, 2, 400, one, b.words(t, 102, "late", 2, nil))
	if before == nil || got["arrival_at"] != before {
		t.Fatalf("arrival moved from %v to %v", before, got["arrival_at"])
	}
}

func TestLateWordsInvalidateHomeTranscript(t *testing.T) {
	b := openV3(t)
	b.row.Metadata.V3 = false
	b.initialize(t)
	one := b.words(t, 100, "first", 1, nil)
	stored := b.publish(t, 1, 300, one)
	stored["home_source_version"] = "before"
	stored["home_list_transcript_source_version"] = "before"
	stored["home_list_transcript"] = "old evidence"
	b.set(t, b.row.ConversationID, stored)
	b.row.CaptureEnd = 103
	got := b.publish(t, 2, 400, one, b.words(t, 102, "late", 2, nil))
	for _, key := range []string{"home_list_transcript", "home_list_transcript_source_version"} {
		if _, exists := got[key]; exists {
			t.Errorf("Home still has %s", key)
		}
	}
}
