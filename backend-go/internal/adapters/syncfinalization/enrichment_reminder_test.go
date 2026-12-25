package syncfinalization

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestEnrichmentReminderParity(t *testing.T) {
	var fixture struct {
		Now      time.Time         `json:"now"`
		Started  time.Time         `json:"started"`
		Zone     string            `json:"zone"`
		Segments []json.RawMessage `json:"segments"`
		Raw      []json.RawMessage `json:"raw"`
		Actions  []map[string]any  `json:"actions"`
		Hash     string            `json:"system_hash"`
		User     string            `json:"user"`
	}
	data, err := os.ReadFile("testdata/enrichment_reminders.json")
	if err != nil {
		t.Fatal(err)
	}
	if err = json.Unmarshal(data, &fixture); err != nil {
		t.Fatal(err)
	}
	ref := finalization.Ref{Owner: "owner", ID: "conversation"}
	job := finalization.JobID(ref, 1)
	g := queuetest.Guarded(t, ref.Owner, job)
	claim := finalization.Claim{Epoch: 1, Intent: finalization.Intent{Ref: ref, Revision: 1, JobID: job, Trigger: rules.SyncUpdate}}
	row := finalization.Conversation{JobID: job, Revision: 1, SyncRevision: 2, Transcript: fixture.Segments}
	n := TextNotes{Profile: TextProfile, Ref: ref, SyncRevision: 2, Clock: clock.Fixed{T: fixture.Now}, StartedAt: fixture.Started, Timezone: fixture.Zone, CaptureTimezone: fixture.Zone, TaskCapture: true, ExplicitReminders: true, Language: "en", ResponseLanguage: "en"}
	plan, err := n.PrepareNotes(t.Context(), g, claim, row)
	if err != nil || len(plan.Messages) != 2 || plan.ReminderEvidence == "" || plan.Messages[1].Text != fixture.User || fmt.Sprintf("%x", sha256.Sum256([]byte(plan.Messages[0].Text))) != fixture.Hash {
		t.Fatalf("capture prompt differs from Python: %v", err)
	}
	items, err := n.ValidateActions(t.Context(), g, claim, row, fixture.Raw)
	if err != nil || len(items) != len(fixture.Actions) {
		t.Fatalf("retained %d of %d: %v", len(items), len(fixture.Actions), err)
	}
	for i, item := range items {
		got, e := json.Marshal(item)
		if e != nil {
			t.Fatal(e)
		}
		want, e := json.Marshal(fixture.Actions[i])
		if e != nil || string(got) != string(want) {
			t.Fatalf("item %d differs: %s vs %s", i, got, want)
		}
	}
	n.ExplicitReminders = false
	disabled, err := n.PrepareNotes(t.Context(), g, claim, row)
	if err != nil || len(disabled.Messages) != 2 || disabled.Messages[0].Text != textSystem || disabled.Messages[1].Text != fixture.User {
		t.Fatal("reminder kill changed capture or kept reminder instructions")
	}
	disabledItems, err := n.ValidateActions(t.Context(), g, claim, row, fixture.Raw)
	if err != nil || len(disabledItems) != len(fixture.Actions) {
		t.Fatal("a reminder was lost while the policy is off")
	}
	for _, item := range disabledItems {
		if item["reminder_intent"] != nil || item["reminder_origin"] != nil {
			t.Fatal("reminder accepted while disabled")
		}
	}
	n.ExplicitReminders = true
	n.RecordedStart = n.StartedAt.Add(-time.Hour)
	changed, err := n.PrepareNotes(t.Context(), g, claim, row)
	if err != nil || changed.ReminderEvidence == plan.ReminderEvidence || changed.Messages[1] != plan.Messages[1] {
		t.Fatal("recorded clock must affect replay identity only")
	}
	row.Transcript[0] = json.RawMessage(`{"id":"s0","speaker_id":2,"is_user":false,"text":"Remind me","start":0,"end":1,"speaker_identity_status":"verified"}`)
	if _, err = n.PrepareNotes(t.Context(), g, claim, row); !errors.Is(err, finalization.ErrInvalid) {
		t.Fatal("accepted identity-bearing source")
	}
}
