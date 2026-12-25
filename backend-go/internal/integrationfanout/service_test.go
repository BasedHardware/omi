package integrationfanout

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestOnlyEnabledCreatedTargetsAreEligible(t *testing.T) {
	t.Parallel()
	active := Target{URL: "https://receiver.example", Enabled: true, Created: true}
	cases := []struct {
		name   string
		change func(*Target)
	}{
		{"owner disabled", func(target *Target) { target.Enabled = false }},
		{"different trigger", func(target *Target) { target.Created = false }},
		{"operationally disabled", func(target *Target) { target.Disabled = true }},
		{"missing URL", func(target *Target) { target.URL = "" }},
	}
	if !eligible(active) {
		t.Fatal("active created-conversation destination was excluded")
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			target := active
			tc.change(&target)
			if eligible(target) {
				t.Fatal("ineligible destination would have been sent")
			}
		})
	}
}

func TestDeliverRejectsMismatchedPersistedKey(t *testing.T) {
	t.Parallel()
	event := Event{ConversationID: "cid", Revision: 2, FanoutKey: "conversation:cid:finalization:1"}
	_, err := (Service{}).Deliver(t.Context(), nil, event, []Target{
		{Enabled: true, Created: true, URL: "https://receiver.example"},
	})
	if err == nil {
		t.Fatal("a key for another revision could be sent")
	}
}

func TestRecoveryIndependentOfSendEligibility(t *testing.T) {
	t.Parallel()
	id := Receipt{ConversationID: "cid", Revision: 1, AppID: "market"}
	original := Attempt{Receipt: id, Disposition: Accepted, RecordUsage: true, ClaimToken: 7}
	settled := map[Receipt]Settlement{id: {Disposition: Accepted, Pending: &original}}
	for _, state := range []string{"disabled", "cleared", "locked", "discarded", "historical", "removed"} {
		t.Run(state, func(t *testing.T) {
			t.Parallel()
			event := Event{
				ConversationID: "cid",
				Revision:       1,
				Locked:         state == "locked",
				Discarded:      state == "discarded",
				Historical:     state == "historical",
			}
			targets := []Target{{AppID: "market", Enabled: state != "disabled", Created: true, URL: "https://example.invalid"}}
			if state == "cleared" {
				targets[0].URL = ""
			}
			if state == "removed" {
				targets = nil
			}
			dest, _, err := planDelivery(event, targets)
			if err != nil || len(dest) != 0 {
				t.Fatalf("destinations=%v err=%v", dest, err)
			}
			report, err := (Service{}).deliverPending(t.Context(), queuetest.Guarded(t, "owner", "job"), event, dest, settled, Budget{})
			if err != nil || len(report.Attempts) != 0 || len(report.Recovered) != 1 || report.Recovered[0] != original {
				t.Fatalf("report=%+v err=%v", report, err)
			}
		})
	}
}

func TestPlanDeliverySkipsHistoricalEvents(t *testing.T) {
	t.Parallel()
	targets := []Target{{AppID: "market", Enabled: true, Created: true, URL: "https://example.invalid"}}
	ordinary, _, err := planDelivery(Event{ConversationID: "cid", Revision: 1}, targets)
	if err != nil || len(ordinary) != 1 {
		t.Fatalf("ordinary event destinations=%v err=%v, want 1", ordinary, err)
	}
	historical, _, err := planDelivery(Event{ConversationID: "cid", Revision: 1, Historical: true}, targets)
	if err != nil || len(historical) != 0 {
		t.Fatalf("historical event destinations=%v err=%v, want 0", historical, err)
	}
}
