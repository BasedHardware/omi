package workstreamstore

import (
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestAttentionLeavesOutAnEarlyRecording(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	now := time.Date(2026, 12, 11, 0, 0, 0, 0, time.UTC)
	store := New(bench.Store, clock.Fixed{T: now}, nil)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "owner"}})
	set := func(path string, fields map[string]any) {
		if _, err := bench.Raw.Doc("users/owner/"+path).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	for id, fields := range map[string]map[string]any{
		"later":      {},
		"early":      {"pre_pairing_quarantined": true},
		"reason":     {"home_hidden_reason": "pre_account_untrusted_capture"},
		"summarized": {"pre_pairing_quarantined": true, "structured": map[string]any{"overview": "x"}},
	} {
		fields["user_title"] = "title of " + id
		set("conversations/"+id, fields)
		set("processing_attention_items/"+id, map[string]any{"id": id, "conversation_id": id, "generation": "g", "active": true, "created_at": now, "retryable": true})
	}
	items, err := store.ListAttention(t.Context(), call, false, 0)
	if err != nil || len(items) != 1 || items[0].Title == nil || *items[0].Title != "title of later" {
		t.Fatalf("attention items: %+v, %v", items, err)
	}
	for _, id := range []string{"early", "reason", "summarized"} {
		row, err := bench.Raw.Doc("users/owner/processing_attention_items/" + id).Get(t.Context())
		if err != nil || row.Data()["active"] != true {
			t.Errorf("%s: %v, %v", id, row.Data(), err)
		}
	}
}

func TestAttentionMarkerProtectsDismissalAndHidesOnlyLinkedItems(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	now := time.Date(2026, 12, 11, 0, 0, 0, 0, time.UTC)
	store := New(b.Store, clock.Fixed{T: now}, nil).WithAttention(AttentionConfig{AgeCutoff: time.Hour})
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "owner"}})
	put := func(path string, data map[string]any) {
		t.Helper()
		if _, err := b.Raw.Doc("users/owner/"+path).Set(t.Context(), data); err != nil {
			t.Fatal(err)
		}
	}
	put("deleted_conversations/gone", map[string]any{"kept_by_merge": true})
	for _, id := range []string{"gone", "alias", "size", "live"} {
		stored := id
		if id == "alias" || id == "size" {
			stored = "gone"
		}
		put("conversations/"+id, map[string]any{"id": stored, "v3_pending": true})
		row := map[string]any{"id": id, "conversation_id": id, "generation": "g", "active": true, "created_at": now.Add(-24 * time.Hour)}
		if id == "size" {
			row["failure_code"] = "v3_size_quarantine"
		}
		put(attentionCollection+"/"+id, row)
		if id != "live" && !errors.Is(store.DismissAttention(t.Context(), call, id), workstreams.ErrAttentionMissing) {
			t.Fatalf("dismissed %s", id)
		}
	}
	items, err := store.ListAttention(t.Context(), call, true, 0)
	if err != nil || len(items) != 1 || items[0].ID != "live" {
		t.Fatalf("items %v, %v", items, err)
	}
	for _, id := range []string{"gone", "alias", "size", "live"} {
		snap, err := b.Raw.Doc("users/owner/" + attentionCollection + "/" + id).Get(t.Context())
		if err != nil || snap.Data()["active"] != true || snap.Data()["dismissed"] != nil {
			t.Fatalf("changed %s: %v", id, err)
		}
	}
}
