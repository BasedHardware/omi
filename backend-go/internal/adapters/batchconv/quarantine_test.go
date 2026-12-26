package batchconv

import (
	"encoding/json"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// TestPairingDates holds the rule to the cases that Python and the readers are held to.
func TestPairingDates(t *testing.T) {
	raw, err := os.ReadFile("../conversationviews/readmodel/disclosure/testdata/pairing_dates.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Name      string         `json:"name"`
		User      map[string]any `json:"user"`
		StartedAt time.Time      `json:"started_at"`
		ArrivalAt *time.Time     `json:"arrival_at"`
		Hidden    bool           `json:"hidden"`
	}
	if err := json.Unmarshal(raw, &cases); err != nil || len(cases) == 0 {
		t.Fatal(len(cases), err)
	}
	for _, c := range cases {
		if c.ArrivalAt == nil {
			continue // The writer always knows when a recording arrived.
		}
		start := float64(c.StartedAt.Unix())
		row := session.Session{
			CaptureStart: start, CaptureEnd: start + 60,
			Metadata: session.Metadata{UntrustedCapture: true, ClientDeviceID: "phone"},
		}
		if got := shouldQuarantineUntrustedCapture(row, c.User, *c.ArrivalAt); got != c.Hidden {
			t.Errorf("%s: marked = %v", c.Name, got)
		}
		// Held audio counts from the day the server took it in, not from its release.
		row.Metadata.HoldAcceptedAt = c.ArrivalAt
		if got := shouldQuarantineUntrustedCapture(row, c.User, c.ArrivalAt.AddDate(0, 0, 30)); got != c.Hidden {
			t.Errorf("%s, held: marked = %v", c.Name, got)
		}
	}
}
