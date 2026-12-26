package batchconv

import (
	"maps"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A phone back online brings a missing piece of an old conversation that the backend saved quietly.
func TestNewWordsTakeTheQuietMarkOff(t *testing.T) {
	talk := time.Unix(1_700_000_000, 0).UTC()
	start := float64(talk.Unix() + 20)
	for name, tc := range map[string]struct {
		stored map[string]any
		want   any
	}{
		"words":                {stored: map[string]any{quietRepair: true}, want: false},
		"never quiet":          {want: nil},
		"a card of v3":         {stored: map[string]any{quietRepair: true, "v3_derived": true}, want: true},
		"a recording of v3":    {stored: map[string]any{quietRepair: true, "recording": true}, want: true},
		"quiet mark taken off": {stored: map[string]any{quietRepair: false}, want: false},
	} {
		t.Run(name, func(t *testing.T) {
			db, ctx := docstoretest.Open(t), t.Context()
			user := db.Raw.Collection("users").Doc(testSessionOwner)
			if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
				t.Fatal(err)
			}
			doc := map[string]any{"id": "old", "client_device_id": "ios_01234567", "status": "completed", "data_protection_level": "standard",
				"started_at": talk, "finished_at": talk.Add(time.Minute), "sync_content_revision": 1,
				"transcript_segments": []any{map[string]any{"id": "held", "text": "Held words.", "start": 5.0, "end": 6.0, "speaker": "SPEAKER_00"}}}
			maps.Copy(doc, tc.stored)
			old := user.Collection("conversations").Doc("old")
			if _, err := old.Set(ctx, doc); err != nil {
				t.Fatal(err)
			}
			writer, a := testSessionWriter(t, db, map[string]int{}), queuetest.Admitting(t, testSessionOwner)
			row := session.Session{UID: testSessionOwner, ID: "session", Kind: session.ExternalUpload, CaptureStart: start, CaptureEnd: start + 1, Revision: 1}
			row.Metadata.ClientDeviceID, row.Metadata.ConversationID = "ios_01234567", "old"
			target, err := writer.Initialize(ctx, a, row)
			if err != nil || target.ID != "old" {
				t.Fatalf("initialize: %+v %v", target, err)
			}
			row.ConversationID, row.Live = target.ID, target.Live
			words := []session.Chunk{sessionResult(row, start, "please call the doctor today")}
			flush := func() map[string]any {
				t.Helper()
				if flushErr := writer.Flush(ctx, a, row, words); flushErr != nil {
					t.Fatal(flushErr)
				}
				snap, readErr := old.Get(ctx)
				if readErr != nil {
					t.Fatal(readErr)
				}
				return snap.Data()
			}
			got := flush()
			if got["sync_content_revision"] != int64(2) || got[quietRepair] != tc.want {
				t.Fatalf("revision %v, quiet %v, want %v", got["sync_content_revision"], got[quietRepair], tc.want)
			}
			// A later revision with the same words is no news.
			got[quietRepair] = true
			if _, err = old.Set(ctx, got); err != nil {
				t.Fatal(err)
			}
			row.Revision++
			if got = flush(); got["sync_content_revision"] != int64(3) || got[quietRepair] != true {
				t.Fatalf("repeat: revision %v, quiet %v", got["sync_content_revision"], got[quietRepair])
			}
		})
	}
}

// The writer for recordings the server keeps follows the same rule, and a repeat of its words changes nothing.
func TestReplacedWordsTakeTheQuietMarkOff(t *testing.T) {
	db, ctx := docstoretest.Open(t), t.Context()
	user := db.Raw.Collection("users").Doc(testSessionOwner)
	if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
		t.Fatal(err)
	}
	start := time.Unix(1_700_000_400, 0).UTC()
	target := user.Collection("conversations").Doc("record")
	if _, err := target.Set(ctx, map[string]any{
		"id": "record", "status": "completed", "data_protection_level": "standard", "record_lane_owner": "batch_live_v1",
		"started_at": start, "created_at": start, "finished_at": start.Add(5 * time.Second), "source": "omi",
		"sync_content_revision": int64(3), quietRepair: true,
		"transcript_segments": []any{map[string]any{"id": "provisional", "text": "provisional", "start": 1.5, "end": 4.5,
			"speaker": "SPEAKER_00", "speaker_id": int64(4), "is_user": false, "person_id": nil}},
	}); err != nil {
		t.Fatal(err)
	}
	writer, a := testSessionWriter(t, db, map[string]int{}), queuetest.Admitting(t, testSessionOwner)
	binding := RecordBinding{TargetID: "record", SegmentIDs: []string{"unit"}, Native: true}
	unit := RecordUnit{CaptureAt: float64(start.Unix()), Duration: 6}
	request := RecordRequest{Plan: RecordPlanInput{
		OwnerID: testSessionOwner, Binding: binding, Span: RecordSpan(binding, unit),
		Incoming: recordTestIncoming(t, testSessionOwner, unit.CaptureAt, "Batch words."),
		Now:      start.Add(time.Hour), ArrivalAt: start.Add(time.Hour), Policy: rules.AssignmentPolicy{RecordedTime: true, VendorTurns: true, ManualEndMarker: true},
	}}
	replace := func() map[string]any {
		t.Helper()
		if _, err := writer.ReplaceRecord(ctx, a, request); err != nil {
			t.Fatal(err)
		}
		snap, err := target.Get(ctx)
		if err != nil {
			t.Fatal(err)
		}
		return snap.Data()
	}
	got := replace()
	if got[quietRepair] != false {
		t.Fatalf("quiet after new words: %v", got[quietRepair])
	}
	got[quietRepair] = true
	if _, err := target.Set(ctx, got); err != nil {
		t.Fatal(err)
	}
	if got = replace(); got[quietRepair] != true {
		t.Fatalf("quiet after a repeat: %v", got[quietRepair])
	}
	got["recording"] = true
	if _, err := target.Set(ctx, got); err != nil {
		t.Fatal(err)
	}
	request.Plan.Incoming = recordTestIncoming(t, testSessionOwner, unit.CaptureAt, "Other words.")
	if got = replace(); got["sync_content_revision"] == int64(4) || got[quietRepair] != true {
		t.Fatalf("a recording of v3: revision %v, quiet %v", got["sync_content_revision"], got[quietRepair])
	}
}
