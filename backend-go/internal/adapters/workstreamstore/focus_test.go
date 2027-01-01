package workstreamstore

import (
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestFocusSessionLifecycle(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	day := time.Date(2026, 12, 11, 0, 0, 0, 0, time.UTC)
	s := New(bench.Store, clock.Fixed{T: day.Add(time.Hour)}, func() (string, error) { return "session", nil })
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "owner"}})
	session, err := s.CreateFocus(t.Context(), call, workstreams.FocusInput{Status: "focused", App: "Editor", Description: "Writing"})
	if err != nil || session.ID != "session" {
		t.Fatalf("create: %v, %v", session, err)
	}
	rows, err := s.ListFocus(t.Context(), call, workstreams.FocusPage{Day: &day, Limit: 100})
	if err != nil || len(rows) != 1 || rows[0].App != "Editor" || rows[0].Message != nil || rows[0].Duration != nil {
		t.Fatalf("list: %v, %v", rows, err)
	}
	if err = s.DeleteFocus(t.Context(), call, session.ID); err != nil {
		t.Fatal(err)
	}
	if err = s.DeleteFocus(t.Context(), call, session.ID); !errors.Is(err, workstreams.ErrFocusMissing) {
		t.Fatalf("delete missing: %v", err)
	}

	bench.Mark(t, "owner", map[string]any{"wipe_status": "pending"})
	_, err = s.CreateFocus(t.Context(), call, workstreams.FocusInput{Status: "focused", App: "Editor", Description: "Writing"})
	if !errors.Is(err, docstore.ErrOwnerDeleting) || bench.Exists(t, "users/owner/focus_sessions/session") {
		t.Fatalf("create during deletion: %v", err)
	}
}

func TestAttentionDismissIsOwnerScopedAndReplayable(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	store := New(bench.Store, clock.Fixed{}, nil)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "owner"}})
	for _, owner := range []string{"owner", "other"} {
		ref := bench.Raw.Doc("users/" + owner + "/processing_attention_items/item")
		if _, err := ref.Set(t.Context(), map[string]any{"active": true, "seen": true, "conversation_id": "c"}); err != nil {
			t.Fatal(err)
		}
	}
	for range 2 {
		if err := store.DismissAttention(t.Context(), call, "item"); err != nil {
			t.Fatal(err)
		}
	}
	for _, owner := range []string{"owner", "other"} {
		row, err := bench.Raw.Doc("users/" + owner + "/processing_attention_items/item").Get(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		fields := row.Data()
		if fields["active"] != (owner == "other") || fields["seen"] != true {
			t.Fatalf("unexpected ledger state: %v", fields)
		}
		if owner == "owner" && fields["dismissed"] != true {
			t.Fatalf("missing dismissal: %v", fields)
		}
	}
	if err := store.DismissAttention(t.Context(), call, "missing"); !errors.Is(err, workstreams.ErrAttentionMissing) {
		t.Fatalf("dismiss missing: %v", err)
	}
}
