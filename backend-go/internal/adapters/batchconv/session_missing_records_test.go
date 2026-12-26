package batchconv

import (
	"cmp"
	"crypto/sha256"
	"encoding/hex"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestMissingTargetChecksTheOtherRecords(t *testing.T) {
	now := time.Date(2026, 12, 25, 12, 0, 0, 0, time.UTC)
	for _, tc := range []struct {
		name            string
		marker          map[string]any
		notice, publish bool
		start           time.Duration // before now, 30 hours when zero
	}{
		{name: "merged then deleted", marker: map[string]any{"deleted_at": now, "created_at": now.Add(-40 * time.Hour), "started_at": now.Add(-40 * time.Hour), "has_merged_sources": true}},
		{name: "unrelated deletion", marker: map[string]any{"deleted_at": now, "created_at": now.Add(-40 * time.Hour), "started_at": now.Add(-40 * time.Hour)}, publish: true},
		{name: "undelivered notice", notice: true},
		{name: "merged and deleted within a fast phone clock", marker: map[string]any{"deleted_at": now.Add(-30*time.Hour - 12*time.Minute), "created_at": now.Add(-40 * time.Hour), "started_at": now.Add(-40 * time.Hour), "has_merged_sources": true}},
		{name: "starts long after it arrived", start: time.Hour},
	} {
		t.Run(tc.name, func(t *testing.T) {
			db, ctx := docstoretest.Open(t), t.Context()
			user := db.Raw.Collection("users").Doc(testSessionOwner)
			if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
				t.Fatal(err)
			}
			if tc.marker != nil {
				if _, err := user.Collection("deleted_conversations").Doc("merged").Set(ctx, tc.marker); err != nil {
					t.Fatal(err)
				}
			}
			if tc.notice {
				key := sha256.Sum256([]byte("go-conversation-notice\x00" + testSessionOwner + "\x00live"))
				if _, err := db.Raw.Collection("conversation_batch_purge_jobs").Doc(hex.EncodeToString(key[:])).Set(ctx, map[string]any{"go_owner": testSessionOwner}); err != nil {
					t.Fatal(err)
				}
			}
			writer := testSessionWriter(t, db, map[string]int{})
			writer.Clock = clock.Fixed{T: now}
			start := float64(now.Add(-cmp.Or(tc.start, 30*time.Hour)).Unix())
			row := session.Session{UID: testSessionOwner, ID: "upload", Kind: session.ExternalUpload, CaptureStart: start, CaptureEnd: start + 10,
				Revision: 1, LastChunkAt: now.Add(-2 * time.Hour), Metadata: session.Metadata{ConversationID: "live", ClientDeviceID: "pendant"}}
			_, err := writer.Initialize(ctx, queuetest.Admitting(t, testSessionOwner), row)
			if made := db.Exists(t, "users/"+testSessionOwner+"/conversations/upload"); made != tc.publish {
				t.Errorf("made=%t want %t: %v", made, tc.publish, err)
			}
		})
	}
}
