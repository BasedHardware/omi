package batchconv

import (
	"maps"
	"testing"
	"time"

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
