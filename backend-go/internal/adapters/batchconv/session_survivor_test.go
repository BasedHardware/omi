package batchconv

import (
	"errors"
	"maps"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A lost match was the device's latest recording. One that is still here clears
// the deletions of older recordings, and nothing else.
func TestSurvivingRecordingClearsOlderDeletions(t *testing.T) {
	now := time.Now().UTC().Truncate(time.Second)
	start := now.Add(-10 * time.Hour)
	older := func(change map[string]any) map[string]any {
		marker := map[string]any{"deleted_at": now, "created_at": start.Add(-5 * time.Hour), "started_at": start.Add(-5 * time.Hour)}
		maps.Copy(marker, change)
		return marker
	}
	legacy := map[string]any{"deleted_at": now, "created_at": start.Add(-5 * time.Hour)}
	for _, tc := range []struct {
		name     string
		survivor map[string]any
		marker   map[string]any
		none     bool // the device has no recording left
		late     bool // the recording was made after the audio arrived
		donor    bool // a merged recording points at the deleted one
		publish  bool
	}{
		{name: "older deletion", marker: older(nil), publish: true},
		{name: "older deletion without a start", marker: legacy, publish: true},
		{name: "older deletion that took in another recording", marker: older(map[string]any{"has_merged_sources": true})},
		{name: "older deletion without a start with a donor left", marker: legacy, donor: true},
		{name: "older deletion with an unknown start", marker: older(map[string]any{"started_at": nil})},
		{name: "older deletion that started later than it was made", marker: older(map[string]any{"started_at": start})},
		{name: "deletion inside the margin", marker: older(map[string]any{"created_at": start.Add(-30 * time.Minute), "started_at": start.Add(-30 * time.Minute)})},
		{name: "deletion of a later recording", marker: older(map[string]any{"created_at": start.Add(time.Minute), "started_at": start.Add(time.Minute)})},
		{name: "no recording left", marker: older(nil), none: true},
		{name: "recording made after the audio arrived", marker: older(nil), late: true},
		{name: "recording deleted", survivor: map[string]any{"deleted": true}, marker: older(nil)},
		{name: "recording of another device", survivor: map[string]any{"client_device_id": "other"}, marker: older(nil)},
		{name: "recording that began after the upload", survivor: map[string]any{"created_at": start.Add(4 * time.Hour), "started_at": start.Add(4 * time.Hour)}, marker: older(nil)},
		{name: "a session's own row", survivor: map[string]any{sessionBinding: "recording"}, marker: older(nil)},
		{name: "old row a backfill marked as a recording", survivor: map[string]any{"v3_backfill_run": "run"}, marker: older(nil)},
		{name: "recording that began before the deleted one", survivor: map[string]any{"created_at": start.Add(-6 * time.Hour)}, marker: older(nil)},
	} {
		t.Run(tc.name, func(t *testing.T) {
			db, ctx := docstoretest.Open(t), t.Context()
			user := db.Raw.Collection("users").Doc(testSessionOwner)
			if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
				t.Fatal(err)
			}
			arrived := now
			if !tc.none {
				fields := map[string]any{"recording": true, "client_device_id": "pendant", "started_at": start, "created_at": start,
					"finished_at": start.Add(time.Hour), "data_protection_level": "standard"}
				maps.Copy(fields, tc.survivor)
				made, err := user.Collection("conversations").Doc("recording").Set(ctx, fields)
				if err != nil {
					t.Fatal(err)
				}
				if arrived = made.UpdateTime.Add(time.Millisecond); tc.late {
					arrived = made.UpdateTime.Add(-time.Millisecond)
				}
			}
			if _, err := user.Collection("deleted_conversations").Doc("gone").Set(ctx, tc.marker); err != nil {
				t.Fatal(err)
			}
			if tc.donor {
				if _, err := user.Collection("conversations").Doc("donor").Set(ctx, map[string]any{"deleted": true, mergedInto: "gone"}); err != nil {
					t.Fatal(err)
				}
			}
			writer := testSessionWriter(t, db, map[string]int{})
			writer.Clock = clock.System{}
			none := ""
			from := float64(start.Add(2 * time.Hour).Unix()) // after the recording ended: the words get their own conversation
			row := session.Session{UID: testSessionOwner, ID: "upload", Kind: session.ExternalUpload, CaptureStart: from, CaptureEnd: from + 10,
				Revision: 1, Live: true, DeviceTarget: &none, DeviceUnsavedSince: arrived, Metadata: session.Metadata{ClientDeviceID: "pendant"}}
			target, err := writer.Initialize(ctx, queuetest.Admitting(t, testSessionOwner), row)
			if tc.publish {
				if err != nil || target.ID != row.ID || target.Live || !db.Exists(t, "users/"+testSessionOwner+"/conversations/"+row.ID) {
					t.Fatalf("target %+v: %v", target, err)
				}
				return
			}
			if !errors.Is(err, session.ErrMissingBinding) || !errors.Is(err, session.ErrInitializeRefused) ||
				db.Exists(t, "users/"+testSessionOwner+"/conversations/"+row.ID) {
				t.Fatalf("a possible deletion was not respected: %v", err)
			}
		})
	}
}
