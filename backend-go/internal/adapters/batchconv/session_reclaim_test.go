package batchconv

import (
	"errors"
	"maps"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A quarantined recording closed as empty keeps its conversation without a link.
// Words that arrive later must reach it, and it must stay quarantined.
func TestLateWordsReturnToTheConversationClosedAsEmpty(t *testing.T) {
	now := time.Date(2026, 12, 16, 12, 0, 0, 0, time.UTC)
	for _, c := range []struct {
		name    string
		change  map[string]any
		owner   map[string]any
		unsaved bool
		want    error
	}{
		{name: "link cleared"},
		{name: "linked to another session", change: map[string]any{sessionBinding: "other"}, want: session.ErrInitializeAbsent},
		{name: "deleted", change: map[string]any{"deleted": true}, want: session.ErrInitializeAbsent},
		{name: "cloud sync turned off", owner: map[string]any{"data_protection_level": "standard", "private_cloud_sync_enabled": false}},
		{name: "end-to-end encryption", owner: map[string]any{"data_protection_level": "e2ee"}, want: ErrPrivacy},
		{name: "may belong to a deleted recording", unsaved: true, want: session.ErrInitializeRefused},
	} {
		t.Run(c.name, func(t *testing.T) {
			ctx, db := t.Context(), docstoretest.Open(t)
			user := db.Raw.Collection("users").Doc(testSessionOwner)
			if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard", "first_pairing_seen_at": now}); err != nil {
				t.Fatal(err)
			}
			writer := SessionWriter{Docs: db.Store, Codec: crypt.New("0123456789abcdef0123456789abcdef"), Clock: clock.Fixed{T: now}, Count: func(string, string, int) {}}
			a := queuetest.Admitting(t, testSessionOwner)
			start := float64(now.Add(-2 * time.Hour).Unix())
			row := session.Session{UID: testSessionOwner, ID: "bss_late", Kind: session.ExternalUpload, CaptureStart: start, CaptureEnd: start + 10,
				Revision: 1, Metadata: session.Metadata{UntrustedCapture: true, ClientDeviceID: "pendant"}}
			target, err := writer.Initialize(ctx, a, row)
			if err != nil {
				t.Fatal(err)
			}
			empty := row
			empty.ConversationID = target.ID
			if err = writer.DiscardEmpty(ctx, a, empty); err != nil {
				t.Fatal(err)
			}
			ref := user.Collection("conversations").Doc(row.ID)
			if c.change != nil {
				doc, getErr := ref.Get(ctx)
				if getErr != nil {
					t.Fatal(getErr)
				}
				fields := doc.Data()
				maps.Copy(fields, c.change)
				if _, err = ref.Set(ctx, fields); err != nil {
					t.Fatal(err)
				}
			}
			if c.owner != nil {
				if _, err = user.Set(ctx, c.owner); err != nil {
					t.Fatal(err)
				}
			}
			if c.unsaved {
				row.DeviceUnsavedSince = now.Add(-time.Hour)
				if _, err = user.Collection("deleted_conversations").Doc("gone").Set(ctx, map[string]any{"deleted_at": now}); err != nil {
					t.Fatal(err)
				}
			}

			target, err = writer.Recover(ctx, a, row)
			if c.want != nil {
				if !errors.Is(err, c.want) {
					t.Fatalf("recovered %+v: %v, want %v", target, err, c.want)
				}
				return
			}
			if err != nil || target.ID != row.ID || target.Live {
				t.Fatalf("recovered %+v: %v", target, err)
			}
			row.ConversationID, row.Protection, row.Revision, row.FirstFlush = target.ID, target.Protection, 2, true
			chunk := sessionResult(row, start, "late words")
			chunk.ReceivedAt = now
			if err = writer.Flush(ctx, a, row, []session.Chunk{chunk}); err != nil {
				t.Fatal(err)
			}
			doc, err := ref.Get(ctx)
			if err != nil {
				t.Fatal(err)
			}
			got := doc.Data()
			if got["sync_batch_session_revision"] != int64(2) || got[quarantineField] != true || got["home_hidden"] != true {
				t.Fatalf("published %#v", got)
			}
		})
	}
}
