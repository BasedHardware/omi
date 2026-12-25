package batchconv

import (
	"errors"
	"testing"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Python sends missing audio with the ID of the closed recording it was refused for
// (utils/sync/missing_audio.py). Audio outside that recording must become a conversation
// of its own, and never appear once the recording was deleted.
func TestNamedAudioOutsideAClosedRecording(t *testing.T) {
	away := map[string]any{"deleted": true, mergedInto: "survivor"}
	for _, tc := range []struct {
		name       string
		start, end float64
		change     map[string]any
		tombstone  bool
		allow      bool
	}{
		{name: "before", start: 800, end: 860, allow: true},
		{name: "after", start: 2100, end: 2160, allow: true},
		{name: "on both sides", start: 800, end: 2160, allow: true},
		{name: "deleted", start: 800, end: 860, change: map[string]any{"deleted": true}},
		{name: "tombstoned", start: 800, end: 860, tombstone: true},
		{name: "merged away", start: 800, end: 860, change: away, allow: true},
		{name: "merged away, then deleted", start: 800, end: 860, change: away, tombstone: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			db := docstoretest.Open(t)
			ctx := t.Context()
			user := db.Raw.Collection("users").Doc(testSessionOwner)
			if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
				t.Fatal(err)
			}
			original := map[string]any{"deleted": false, "record_lane_owner": "batch_live_v1", "record_audio_closed": true,
				"started_at": partTime(1000), "finished_at": partTime(2000), "client_device_id": "android_old"}
			for field, value := range tc.change {
				original[field] = value
			}
			if _, err := user.Collection("conversations").Doc("original").Set(ctx, original); err != nil {
				t.Fatal(err)
			}
			if tc.tombstone {
				if _, err := user.Collection("deleted_conversations").Doc("original").Set(ctx, map[string]any{"deleted_at": partTime(3000)}); err != nil {
					t.Fatal(err)
				}
			}
			row := session.Session{UID: testSessionOwner, ID: "upload", Kind: session.ExternalUpload,
				CaptureStart: tc.start, CaptureEnd: tc.end, Revision: 1,
				Metadata: session.Metadata{ConversationID: "original", ClientDeviceID: "android_new"}}
			got, err := testSessionWriter(t, db, map[string]int{}).Initialize(ctx, queuetest.Admitting(t, testSessionOwner), row)
			_, readErr := user.Collection("conversations").Doc(row.ID).Get(ctx)
			if tc.allow {
				if err != nil || got.ID != row.ID || got.Live || readErr != nil {
					t.Fatalf("want its own conversation, got %+v: initialize=%v read=%v", got, err, readErr)
				}
				return
			}
			if !errors.Is(err, session.ErrDeleted) || status.Code(readErr) != codes.NotFound {
				t.Fatalf("a deleted recording came back: initialize=%v read=%v", err, status.Code(readErr))
			}
		})
	}
}
