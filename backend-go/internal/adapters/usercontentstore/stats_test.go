package usercontentstore_test

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestPeopleStatsSkipDeletedConversations(t *testing.T) {
	t.Parallel()
	docs := docstoretest.Open(t)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "owner"}})
	store := usercontentstore.New(docs.Store, nil, clock.Fixed{}, nil)
	if _, err := docs.Raw.Doc("users/owner/people/p").Set(t.Context(), map[string]any{"id": "p", "name": "Example"}); err != nil {
		t.Fatal(err)
	}
	start := time.Date(2026, 1, 2, 0, 0, 0, 0, time.UTC)
	// The rows that must not count are the newest, so they would also move last_heard_at.
	for i, row := range []map[string]any{{}, {"deleted": false}, {"deleted": true}, {"discarded": true}} {
		row["created_at"] = start.Add(time.Duration(i) * time.Hour)
		row["transcript_segments"] = []map[string]any{{"person_id": "p", "start": 0, "end": 10, "speaker_match_source": "auto"}}
		if _, _, err := docs.Raw.Collection("users/owner/conversations").Add(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	people, err := store.People(t.Context(), call, usercontent.PersonOptions{Stats: true})
	if err != nil || len(people) != 1 {
		t.Fatalf("people: %v %v", people, err)
	}
	got := people[0]
	if got["conversation_count"] != 2 || got["auto_conversation_count"] != 2 || got["talk_seconds"] != 20.0 || got["last_heard_at"] != start.Add(time.Hour) {
		t.Fatalf("stats count only kept conversations: %v", got)
	}
}
