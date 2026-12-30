package homeproject

import (
	"encoding/json"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

func TestRecordingProjection(t *testing.T) {
	b, err := os.ReadFile("../../../../recording/states.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases map[string]string
	if err = json.Unmarshal(b, &cases); err != nil || len(cases) != 10 {
		t.Fatal(err)
	}
	for state, step := range cases {
		row := map[string]any{"go_recording_state": state}
		p := newProjector(nil, time.Time{})
		p.homeStep(row, false)
		got, ok := row[keyHomeStep].(string)
		if !ok && row[keyHomeStep] != nil {
			t.Fatal(state, row)
		}
		if got != step || (row["allowance_held"] == true) != (state == "held") || state == "failed" && (row[keyStatus] != "completed" || row["tile_state"] != "failed") {
			t.Error(state, row)
		}
	}
}

func TestCardHoldRecordingStateReads(t *testing.T) {
	for _, enabled := range []string{"false", "true"} {
		cfg := readmodel.HomeConfig{"GO_RECORDING_STATE_READS": enabled}
		row := map[string]any{"go_recording_state": "failed", keyStatus: statusCompleted}
		if err := CardHold(row, time.Time{}, cfg); err != nil {
			t.Fatal(err)
		}
		if (row[keyHomeStep] == stepFailed) != (enabled == "true") {
			t.Fatalf("GO_RECORDING_STATE_READS=%s: %+v", enabled, row)
		}
	}
}
