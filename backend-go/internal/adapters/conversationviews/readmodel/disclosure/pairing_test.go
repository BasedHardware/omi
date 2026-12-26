package disclosure

import (
	"testing"
	"time"
)

func TestAConfirmedAccountOpensItsEarlyRecordings(t *testing.T) {
	t.Parallel()
	paired := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)
	early := paired.Add(-48 * time.Hour)
	row := map[string]any{"capture_time_trust": "untrusted", "started_at": early, "finished_at": early}
	for confirmed, want := range map[any]bool{nil: false, "soon": false, paired: true} {
		cards := &Cards{user: map[string]any{"first_device_paired_at": paired, "early_recordings_confirmed_at": confirmed}}
		if got, err := cards.pairingAllows(row); err != nil || got != want {
			t.Errorf("confirmed %v: %v %v", confirmed, got, err)
		}
	}
}
