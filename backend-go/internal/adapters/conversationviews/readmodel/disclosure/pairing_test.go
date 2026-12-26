package disclosure

import (
	"testing"
	"time"
)

// Support opens one recording at a time: another one of the same account stays closed, and a stored mark always wins.
func TestOnlyAnOpenedEarlyRecordingIsShown(t *testing.T) {
	t.Parallel()
	paired := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)
	early := paired.Add(-48 * time.Hour)
	cards := &Cards{user: map[string]any{"first_device_paired_at": paired}}
	for _, tc := range []struct {
		opened, marked any
		want           bool
	}{{true, nil, true}, {nil, nil, false}, {"yes", nil, false}, {true, true, false}} {
		row := map[string]any{
			"capture_time_trust": "untrusted", "started_at": early, "finished_at": early,
			"early_recording_opened": tc.opened, "pre_pairing_quarantined": tc.marked,
		}
		if got, err := cards.pairingAllows(row); err != nil || got != tc.want {
			t.Errorf("%+v: %v %v", tc, got, err)
		}
	}
}
