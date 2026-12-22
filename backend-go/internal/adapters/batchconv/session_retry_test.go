package batchconv

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSessionRetryAfterLostPublicationResponse(t *testing.T) {
	for _, cut := range []struct {
		name  string
		field string
		value any
	}{
		{"tombstoned", "deleted", true},
		{"rebound", sessionBinding, "next-session"},
	} {
		t.Run(cut.name, func(t *testing.T) {
			ctx := t.Context()
			db := docstoretest.Open(t)
			user := db.Raw.Collection("users").Doc(testSessionOwner)
			if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
				t.Fatal(err)
			}
			writer := testSessionWriter(t, db, map[string]int{})
			a := queuetest.Admitting(t, testSessionOwner)
			row := session.Session{UID: testSessionOwner, ID: "session", CaptureStart: 100, CaptureEnd: 101, Revision: 1}
			// Lose the initialization result before the caller records the binding.
			if _, err := writer.Initialize(ctx, a, row); err != nil {
				t.Fatal(err)
			}
			target, err := writer.Recover(ctx, a, row)
			if err != nil || target.ID != row.ID || target.Live || target.Protection != "standard" {
				t.Fatalf("recovered binding: %+v %v", target, err)
			}
			row.ConversationID, row.Protection = target.ID, target.Protection
			ref := user.Collection("conversations").Doc(target.ID)
			chunks := []session.Chunk{sessionResult(row, 100, "speech")}
			if err = writer.Flush(ctx, a, row, chunks); err != nil {
				t.Fatal(err)
			}
			first, err := ref.Get(ctx)
			if err != nil || first.Data()["sync_batch_session_revision"] != row.Revision {
				t.Fatalf("first publication: %v %v", first, err)
			}
			if err = writer.Flush(ctx, a, row, chunks); err != nil {
				t.Fatal(err)
			}
			replay, err := ref.Get(ctx)
			if err != nil || !replay.UpdateTime.Equal(first.UpdateTime) {
				t.Fatalf("retry rewrote the published revision: %v", err)
			}

			fields := replay.Data()
			fields[cut.field] = cut.value
			changed, err := ref.Set(ctx, fields)
			if err != nil {
				t.Fatal(err)
			}
			row.Revision++
			if err = writer.Flush(ctx, a, row, chunks); !errors.Is(err, session.ErrDeleted) {
				t.Fatalf("stale flush: %v", err)
			}
			if err = writer.DiscardEmpty(ctx, a, row); !errors.Is(err, session.ErrDeleted) {
				t.Fatalf("stale discard: %v", err)
			}
			if _, err = writer.Recover(ctx, a, row); !errors.Is(err, session.ErrDeleted) {
				t.Fatalf("stale recovery: %v", err)
			}
			after, err := ref.Get(ctx)
			if err != nil || !after.UpdateTime.Equal(changed.UpdateTime) {
				t.Fatalf("stale session modified the conversation: %v", err)
			}
		})
	}
}

func TestInitializeRefusalAfterTransactionRetry(t *testing.T) {
	if err := initializationError(session.ExternalUpload, 1, docstore.ErrOwnerDeleting); !errors.Is(err, docstore.ErrOwnerDeleting) || errors.Is(err, session.ErrInitializeRefused) {
		t.Fatalf("owner fence after possible commit must keep the attempt: %v", err)
	}
	refused := errors.Join(ErrPrivacy, session.ErrInitializeRefused)
	if err := initializationError(session.ExternalUpload, 1, refused); !errors.Is(err, session.ErrInitializeRefused) || !errors.Is(err, ErrPrivacy) {
		t.Fatalf("single precommit refusal: %v", err)
	}
	if err := initializationError(session.ExternalUpload, 2, refused); !errors.Is(err, session.ErrMissingBinding) || errors.Is(err, session.ErrInitializeRefused) {
		t.Fatalf("second callback cleared an ambiguous attempt: %v", err)
	}
}

func TestAccountFenceOnEmptySession(t *testing.T) {
	db := docstoretest.Open(t)
	writer := testSessionWriter(t, db, map[string]int{})
	a := queuetest.Admitting(t, testSessionOwner)
	db.Mark(t, testSessionOwner, map[string]any{"wipe_status": "pending"})
	row := session.Session{UID: testSessionOwner, ID: "session", ConversationID: "session"}
	for _, kind := range []session.Kind{"", session.ExternalUpload, session.WAL} {
		row.Kind = kind
		want := docstore.ErrOwnerDeleting
		if kind == session.WAL {
			want = session.ErrDeleted
		}
		if err := writer.DiscardEmpty(t.Context(), a, row); !errors.Is(err, want) {
			t.Fatalf("discard %q: %v", kind, err)
		}
	}
}
