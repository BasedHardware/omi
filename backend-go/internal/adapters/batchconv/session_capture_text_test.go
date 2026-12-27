package batchconv

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Finish and late uploads belong to the capture clock but not to the ambient one,
// as does a vendor result without speaker turns, and neither clock trusts an estimated capture time.
func TestCaptureTextCoversFinishedAndLateAudio(t *testing.T) {
	received := time.Unix(200_000, 0)
	var ambient, captured int
	s := SessionWriter{Clock: clock.Fixed{T: received.Add(5 * time.Second)},
		ObserveAmbientText: func(float64) { ambient++ },
		ObserveCaptureText: func(_, _ time.Duration) { captured++ },
	}
	fresh := session.Chunk{Key: "fresh", CaptureEnd: 199_990, ReceivedAt: received}
	late := session.Chunk{Key: "late", CaptureEnd: 100_000, ReceivedAt: received}
	vendor := session.Chunk{Key: "vendor", CaptureEnd: 199_990, ReceivedAt: received}
	flush := func(row session.Session, wantAmbient, wantCaptured int) {
		t.Helper()
		ambient, captured = 0, 0
		added := s.newScopes(row)
		if added != nil {
			added["final:batch:fresh"], added["final:batch:late"], added["sync:vendor"] = true, true, true
		}
		if err := s.observeFlush(row, []session.Chunk{fresh, late, vendor}, added, nil); err != nil {
			t.Fatal(err)
		}
		if ambient != wantAmbient || captured != wantCaptured {
			t.Errorf("ambient %d, capture %d; want %d, %d", ambient, captured, wantAmbient, wantCaptured)
		}
	}
	flush(session.Session{}, 1, 3)
	flush(session.Session{Finish: &session.Finish{}}, 0, 3)
	flush(session.Session{Metadata: session.Metadata{UntrustedCapture: true}}, 0, 0)
}
