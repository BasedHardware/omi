package usercontentstore

import (
	"context"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// A person's numbers and the summary rating come only from recordings that open.
func TestEarlyRecordingsGiveNoStatsAndNoRating(t *testing.T) {
	t.Parallel()
	docs := docstoretest.Open(t)
	put := func(path string, row record) {
		if _, err := docs.Raw.Doc(path).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	at := time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)
	for i, id := range []string{"later", "early", "reason"} {
		put("users/owner/conversations/"+id, record{
			"id": id, "discarded": false, "created_at": at.Add(time.Duration(i) * time.Hour), "started_at": at.Add(time.Duration(i) * time.Hour),
			"pre_pairing_quarantined": id == "early", "home_hidden_reason": map[string]any{"reason": "pre_account_untrusted_capture"}[id],
			"transcript_segments": []any{record{"person_id": "p", "start": 0.0, "end": 9.0}},
		})
		put("analytics/"+legacyID("memory_summary"+id), record{"uid": "owner", "value": 1})
	}
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "owner"}})
	s := New(docs.Store, nil, clock.Fixed{}, nil)
	// This test seeds already-decoded, uncorrected segments.
	s.PrepareSpeech = func(context.Context, docstore.TenantReadTx, string, string, record, *int, bool) error { return nil }
	person := record{"id": "p"}
	err := docs.Store.ReadTenant(t.Context(), call, func(tx docstore.TenantReadTx) error {
		_, readErr := s.attachStats(t.Context(), tx, "owner", []record{person}, map[string]*personStats{}, at)
		return readErr
	})
	if err != nil || person["conversation_count"] != 1 || person["last_heard_at"] != at.Format(time.RFC3339) {
		t.Fatal(person, err)
	}
	for id, shown := range map[string]bool{"later": true, "early": false, "reason": false} {
		if rating, err := s.SummaryRating(t.Context(), call, id); err != nil || (rating != nil) != shown {
			t.Error(id, rating, err)
		}
	}
}
