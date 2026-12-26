package batchconv

import (
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// The server removes a live conversation that stayed empty and leaves no tombstone.
// An upload that names it gets its own conversation, unless the owner may have deleted it.
func TestUploadNamingAMissingConversation(t *testing.T) {
	now := time.Date(2026, 12, 25, 12, 0, 0, 0, time.UTC)
	saved := "live"
	for _, tc := range []struct {
		name      string
		age       time.Duration
		waited    time.Duration
		tombstone bool
		change    func(*session.Session)
		publish   bool
	}{
		{name: "removed by the server", age: 30 * time.Hour, waited: time.Hour, publish: true},
		{name: "at the age limit", age: lostMatchAge, waited: time.Hour, publish: true},
		{name: "deleted by the owner", age: 30 * time.Hour, waited: time.Hour, tombstone: true},
		{name: "may not be written yet", age: 2 * time.Hour, waited: time.Hour - time.Second},
		{name: "arrival unknown", age: 30 * time.Hour, change: func(row *session.Session) { row.LastChunkAt = time.Time{} }},
		{name: "a tombstone may have expired", age: lostMatchAge + time.Second, waited: time.Hour},
		{name: "native recording", age: 30 * time.Hour, waited: time.Hour, change: func(row *session.Session) { row.Kind = session.NativeRecord }},
		{name: "saved device match", age: 30 * time.Hour, waited: time.Hour, change: func(row *session.Session) {
			row.Metadata.ConversationID, row.DeviceTarget = "", &saved
		}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			db, ctx := docstoretest.Open(t), t.Context()
			user := db.Raw.Collection("users").Doc(testSessionOwner)
			if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
				t.Fatal(err)
			}
			if tc.tombstone {
				if _, err := user.Collection("deleted_conversations").Doc("live").Set(ctx, map[string]any{"deleted_at": now}); err != nil {
					t.Fatal(err)
				}
			}
			writer := testSessionWriter(t, db, map[string]int{})
			writer.Clock = clock.Fixed{T: now}
			start := float64(now.Add(-tc.age).Unix())
			row := session.Session{UID: testSessionOwner, ID: "upload", Kind: session.ExternalUpload, CaptureStart: start, CaptureEnd: start + 10,
				Revision: 1, LastChunkAt: now.Add(-tc.waited), Metadata: session.Metadata{ConversationID: "live", ClientDeviceID: "pendant"}}
			if tc.change != nil {
				tc.change(&row)
			}
			target, err := writer.Initialize(ctx, queuetest.Admitting(t, testSessionOwner), row)
			made := db.Exists(t, "users/"+testSessionOwner+"/conversations/upload")
			_, deleted := errors.AsType[session.InitializationDeletionError](err)
			switch {
			case tc.publish:
				if err != nil || target.ID != row.ID || target.Live || !made {
					t.Fatalf("target %+v: %v", target, err)
				}
			case made || deleted != tc.tombstone || !tc.tombstone && !errors.Is(err, session.ErrInitializeRefused):
				t.Fatalf("made=%t: %v", made, err)
			}
		})
	}
}
