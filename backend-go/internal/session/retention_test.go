package session

import "testing"

func TestRetainedFinish(t *testing.T) {
	row := completedRecording()
	patch, ok := NewReadyPatch(row, 7, seal(), finishNow)
	if !ok || RetainedCapture(nil) {
		t.Fatal("unmarked recording refused")
	}
	row.Retained = true
	if _, ok := NewReadyPatch(row, 7, seal(), finishNow); ok || SealBarrier(row) == SealReady {
		t.Fatal("ready")
	}
	if _, ok := NativeManualBinding(patch.apply(row), ""); ok {
		t.Fatal("bound prior proof")
	}
	if _, ok := TranscriptIdentity(row); ok || MatchesSeal(row, nil) {
		t.Fatal("accepted transcript")
	}
	requested := requestedRecording()
	requested.Retained = true
	if got, err := RequestedFinish(requested, finishCID, true, FinishUnit{InputRevision: IntValue(7)}, finishNow, noWindow); err != nil || got.Changed() {
		t.Fatalf("requested: %+v %v", got, err)
	}
}
