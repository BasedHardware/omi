package workstreamstore

import (
	"testing"
	"time"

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

func TestAttentionTitleOfAConversationThatNamesDeletedLines(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	now := time.Date(2026, 12, 11, 0, 0, 0, 0, time.UTC)
	store := New(bench.Store, clock.Fixed{T: now}, nil)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "owner"}})
	marks := map[string]any{
		"plain": nil, "empty": []any{map[string]any{"ids": []any{}}},
		"lines": []any{map[string]any{"ids": []any{"line"}}},
		"time":  []any{map[string]any{"conversation_id": "gone", "start": now, "end": now.Add(time.Minute)}},
	}
	for id, mark := range marks {
		for path, fields := range map[string]map[string]any{
			"conversations/" + id:              {"v3_beside_unmarked": mark, "structured": map[string]any{"title": "title of " + id}},
			"processing_attention_items/" + id: {"id": id, "conversation_id": id, "generation": "g", "active": true, "created_at": now, "retryable": true},
		} {
			if _, err := bench.Raw.Doc("users/owner/"+path).Set(t.Context(), fields); err != nil {
				t.Fatal(err)
			}
		}
	}
	items, err := store.ListAttention(t.Context(), call, false, 0)
	if err != nil || len(items) != len(marks) {
		t.Fatalf("attention items: %+v, %v", items, err)
	}
	for _, item := range items {
		if hidden := item.ConversationID == "lines" || item.ConversationID == "time"; hidden != (item.Title == nil) {
			t.Errorf("%s: title %v", item.ConversationID, item.Title)
		}
	}
}
