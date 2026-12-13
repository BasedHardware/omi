package rules_test

import (
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

func TestOnlyACaptureEvidenceFrameObjectIsAClaim(t *testing.T) {
	t.Parallel()
	long := `{"type":"capture_evidence_frame","pad":"` + strings.Repeat("x", rules.MaxFrameBytes) + `"}`
	// Python decodes the escape and pairs the claim itself; the edge forwards it as text.
	escaped := `{"type":"capture` + `\` + `u005fevidence_frame","version":1}`
	for text, want := range map[string]rules.ClientText{
		`{"type":"capture_evidence_frame","version":1,"byte_length":3}`: rules.ClientClaim,
		`{"type": "capture_evidence_frame"}`:                            rules.ClientClaim,
		escaped:                                                         rules.ClientBarrier,
		`{"type":"x","type":"capture_evidence_frame"}`:                  rules.ClientClaim,
		`{"type":"capture_evidence_frame","type":"end_checkpoint"}`:     rules.ClientBarrier,
		`{"type":"end_checkpoint","version":1}`:                         rules.ClientBarrier,
		`{"note":"capture_evidence_frame"}`:                             rules.ClientBarrier,
		`["capture_evidence_frame"]`:                                    rules.ClientBarrier,
		`{"type":["capture_evidence_frame"]}`:                           rules.ClientBarrier,
		`{"type":"capture_evidence_frame","x":NaN}`:                     rules.ClientBarrier,
		`capture_evidence_frame`:                                        rules.ClientBarrier,
		long:                                                            rules.ClientBarrier,
	} {
		if got := rules.ClassifyClientText([]byte(text)); got != want {
			t.Errorf("%.60s: got %v, want %v", text, got, want)
		}
	}
}
