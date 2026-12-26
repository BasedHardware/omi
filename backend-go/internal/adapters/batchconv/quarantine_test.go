package batchconv

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestAConfirmedAccountGetsNoNewMark(t *testing.T) {
	paired := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)
	row := session.Session{
		CaptureStart: float64(paired.Add(-48 * time.Hour).Unix()),
		CaptureEnd:   float64(paired.Add(-47 * time.Hour).Unix()),
		Metadata:     session.Metadata{UntrustedCapture: true},
	}
	policy := map[string]any{"first_device_paired_at": paired}
	if !shouldQuarantineUntrustedCapture(row, policy) {
		t.Fatal("a recording from before the first pairing is marked")
	}
	policy[confirmedField] = paired
	if shouldQuarantineUntrustedCapture(row, policy) {
		t.Fatal("Support confirmed that the account's early recordings are its owner's own")
	}
}
