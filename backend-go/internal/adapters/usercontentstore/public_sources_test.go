package usercontentstore_test

import (
	"encoding/json"
	"errors"
	"maps"
	"os"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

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
	public := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}})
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
			routes := usercontent.Unit(b.base.Ports(), clock.Fixed{T: b.now}).Routes
			shared := routes[slices.IndexFunc(routes, func(r apix.Route) bool {
				return strings.HasSuffix(r.Pattern, "/daily-summaries/{summary_id}/shared")
			})]
			for _, section := range []string{"conversation_refs", "earlier_recap_refs"} {
				recap := map[string]any{"headline": "synthetic", "date": "2026-01-02", "visibility": "shared"}
				maps.Copy(recap, list(section, "id", "source"))
				id := b.owner + "-" + section
				b.setDoc(t, owner+"/daily_summaries/"+id, recap)
				b.setRedis(t, "daily-summary:"+id, b.owner)
				out, err := shared.Handle(t.Context(), public, apix.Input{Path: func(string) string { return id }})
				body, opened := out.Body.(usercontent.Record)
				var refusal *apix.Error
				if tc.Shown {
					if err != nil || body["headline"] != "synthetic" {
						t.Errorf("%s: %v, %v", section, out.Body, err)
					}
				} else if !errors.As(err, &refusal) || refusal.Status != 404 || opened {
					t.Errorf("%s: %v, %v, want 404", section, out.Body, err)
				}
			}
		})
	}
}
