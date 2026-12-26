package rules

import "testing"

func TestComputeEvidenceDistinguishesUnknownAndZero(t *testing.T) {
	t.Parallel()
	unknown := ComputeEvidence{}
	measured := ComputeEvidence{SpeechSeconds: new(float64)}
	if unknown.SpeechSeconds != nil || measured.SpeechSeconds == nil || *measured.SpeechSeconds != 0 {
		t.Fatal("nil means unknown; only a supplied zero means measured silence")
	}
}

func TestPriorityMatchesPythonWire(t *testing.T) {
	t.Parallel()
	if Fresh != 0 || Recent != 1 || Deep != 2 {
		t.Fatal("priority numbers must match the Python scheduler")
	}
}
