package sessionstore

import (
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
)

func TestRecordingDispositions(t *testing.T) {
	t.Parallel()
	cuts := []rules.RecordingCut{{ID: "a", Limit: 2}, {ID: "b", First: 2, Limit: 3}}
	digest := strings.Repeat("0", 64)
	proofs := []PartReadback{{ID: "a", Frames: 2, Original: digest, Stored: digest}, {ID: "b", Frames: 1, Silent: true}}
	states, ok := RecordingDispositions(cuts, proofs)
	if !ok || states[0] != "original_stored" || states[1] != "silent" {
		t.Fatal(states)
	}
	for _, bad := range [][]PartReadback{proofs[:1], {proofs[1], proofs[0]}, {{ID: "a", Frames: 1, Original: digest, Stored: digest}, proofs[1]}, {{ID: "a", Frames: 2, Original: digest, Stored: strings.Repeat("1", 64)}, proofs[1]}} {
		if _, ok := RecordingDispositions(cuts, bad); ok {
			t.Fatal("bad readback")
		}
	}
}
