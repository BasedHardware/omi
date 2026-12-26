package disclosure

import (
	"encoding/json"
	"os"
	"testing"
)

// TestPairingDates holds the rule to the cases that Python and the batch writer are held to.
func TestPairingDates(t *testing.T) {
	raw, err := os.ReadFile("testdata/pairing_dates.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Name      string         `json:"name"`
		User      map[string]any `json:"user"`
		StartedAt string         `json:"started_at"`
		ArrivalAt any            `json:"arrival_at"`
		Hidden    bool           `json:"hidden"`
	}
	if err := json.Unmarshal(raw, &cases); err != nil || len(cases) == 0 {
		t.Fatal(len(cases), err)
	}
	for _, c := range cases {
		row := map[string]any{
			"id": "c", "capture_time_trust": "untrusted", "client_device_id": "phone",
			"started_at": c.StartedAt, "arrival_at": c.ArrivalAt,
		}
		allowed, err := New(&memory{docs: map[string]map[string]any{"": c.User}}, owner).Allowed(row)
		if err != nil || allowed == c.Hidden {
			t.Errorf("%s: allowed = %v, %v", c.Name, allowed, err)
		}
	}
}
