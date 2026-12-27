package usercontentstore_test

import (
	"encoding/json"
	"errors"
	"maps"
	"os"
	"slices"
	"strings"
	"testing"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// openRecap shares a recap with these sources and returns the status a stranger gets.
func openRecap(t *testing.T, b sliceBBench, store *usercontentstore.Store, sources map[string]any) int {
	t.Helper()
	recap := map[string]any{"headline": "synthetic", "date": "2026-01-02", "visibility": "shared"}
	maps.Copy(recap, sources)
	id := uuid.NewString()
	b.setDoc(t, "users/"+b.owner+"/daily_summaries/"+id, recap)
	b.setRedis(t, "daily-summary:"+id, b.owner)
	routes := usercontent.Unit(store.Ports(), clock.Fixed{T: b.now}).Routes
	shared := routes[slices.IndexFunc(routes, func(r apix.Route) bool {
		return strings.HasSuffix(r.Pattern, "/daily-summaries/{summary_id}/shared")
	})]
	public := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}})
	out, err := shared.Handle(t.Context(), public, apix.Input{Path: func(string) string { return id }})
	body, opened := out.Body.(usercontent.Record)
	var refusal *apix.Error
	switch {
	case err == nil && body["headline"] == "synthetic":
		return 200
	case opened || !errors.As(err, &refusal):
		t.Fatalf("%v, %v", out.Body, err)
	}
	return refusal.Status
}

// The same cases as test_public_answer_sources.py (backend/tests/unit).
func TestSharedFollowsWhatIsBehindASource(t *testing.T) {
	t.Parallel()
	raw, err := os.ReadFile("../../../../contracts/public_answer_sources.json")
	if err != nil {
		t.Fatal(err)
	}
	var contract struct {
		Cases map[string]struct {
			Shown         bool                      `json:"shown"`
			Unclear       bool                      `json:"unclear"`
			GoStatus      int                       `json:"go_status"`
			Recap         map[string]any            `json:"recap"`
			User          map[string]any            `json:"user"`
			Conversations map[string]map[string]any `json:"conversations"`
			Deleted       map[string]map[string]any `json:"deleted_conversations"`
		} `json:"cases"`
	}
	if err := json.Unmarshal(raw, &contract); err != nil {
		t.Fatal(err)
	}
	if len(contract.Cases) < 40 {
		t.Fatalf("%d cases", len(contract.Cases))
	}
	for name, tc := range contract.Cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			b := openSliceBBench(t)
			owner := "users/" + b.owner
			if tc.User != nil {
				b.setDoc(t, owner, tc.User)
			}
			for id, row := range tc.Conversations {
				if row["owner_uid"] == "OWNER" {
					row["owner_uid"] = b.owner
				}
				b.setDoc(t, owner+"/conversations/"+id, row)
			}
			for id, marker := range tc.Deleted {
				b.setDoc(t, owner+"/deleted_conversations/"+id, marker)
			}
			want := 404
			switch {
			case tc.GoStatus != 0:
				want = tc.GoStatus
			case tc.Unclear:
				want = 503
			case tc.Shown:
				want = 200
			}
			recaps := []map[string]any{tc.Recap}
			if tc.Recap == nil {
				recaps = []map[string]any{list("conversation_refs", "id", "source"), list("earlier_recap_refs", "id", "source")}
			}
			for _, sources := range recaps {
				if got := openRecap(t, b, b.base, sources); got != want {
					t.Errorf("%v: %d, want %d", sources, got, want)
				}
			}
		})
	}
}

// A query that ends early looks like one that found less, and a row that is gone can be fine.
func TestSharedConfirmsThatASourceIsMissing(t *testing.T) {
	b := openSliceBBench(t)
	rows := "users/" + b.owner + "/conversations/"
	cut := usercontentstore.New(b.docs.EndingEarly(t, rows+"zz"), b.cache, clock.Fixed{T: b.now}, nil)
	b.setDoc(t, rows+"aa", map[string]any{})
	b.setDoc(t, rows+"zz", map[string]any{"pre_pairing_quarantined": true})
	donors := []any{"aa", "zz"}
	for id, row := range map[string]map[string]any{
		"sync":      {"sync_merged_from": donors},
		"by-hand":   {"external_data": map[string]any{"merge_metadata": map[string]any{"source_conversation_ids": donors}}},
		"recording": {"v3_recording_ids": donors},
		"named":     {"sync_merged_into": "zz", "deleted": true},
	} {
		b.setDoc(t, rows+id, row)
		sources := list("conversation_refs", "id", id)
		if got := openRecap(t, b, b.base, sources); got != 404 {
			t.Errorf("%s, all rows: %d", id, got)
		}
		if got := openRecap(t, b, cut, sources); got != 503 {
			t.Errorf("%s, a row left out: %d", id, got)
		}
	}
	b.setDoc(t, rows+"zz", map[string]any{})
	if got := openRecap(t, b, b.base, list("conversation_refs", "id", "sync")); got != 200 {
		t.Errorf("nothing hidden: %d", got)
	}
}
