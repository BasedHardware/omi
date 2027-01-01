package users

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestRoutePolicies(t *testing.T) {
	t.Parallel()
	apitest.CheckPolicies(t, Unit(Ports{}))
}

func TestFeedbackValidation(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		body  string
		valid bool
	}{
		{`{"reason":"other","details":"  note  ","days_without_connection":3}`, true},
		{`{"reason":"other","details":"  ","days_without_connection":3}`, false},
		{`{"reason":"other","details":"note","days_without_connection":3,"extra":true}`, false},
	} {
		got, err := decodeFeedback(apix.Input{Body: []byte(tc.body)})
		if (err == nil) != tc.valid || (err == nil && *got.Details != "note") {
			t.Errorf("feedback %s: got %+v, error %v", tc.body, got, err)
		}
	}
}

func TestRecordingQuery(t *testing.T) {
	t.Parallel()
	for _, value := range []string{"F", "n", "0", "Off"} {
		patch, err := decodeRecording(apix.Input{Query: func(string) []string { return []string{"true", value} }})
		if err != nil || patch.Recording == nil || *patch.Recording {
			t.Fatalf("value %q = %+v, %v", value, patch, err)
		}
	}
}

func TestAssistantScalarWire(t *testing.T) {
	t.Parallel()
	got, err := decodeAssistant(apix.Input{Body: []byte(`{"shared":{"analysis_delay":"1_0.0","glow_overlay_enabled":"OFF"}}`)})
	raw, e := json.Marshal(got)
	if err != nil || e != nil || string(raw) != `{"shared":{"analysis_delay":10,"glow_overlay_enabled":false}}` {
		t.Fatalf("patch=%s, %v, %v", raw, e, err)
	}
	_, err = decodeAssistant(apix.Input{Body: []byte(`{"focus":{"enabled":"sometimes"}}`)})
	if err == nil || err.Status != 422 {
		t.Fatalf("validation=%v", err)
	}
	raw, e = json.Marshal(err.Detail)
	if e != nil || !strings.Contains(string(raw), `"loc":["body","focus","enabled"]`) || !strings.Contains(string(raw), `"input":"sometimes"`) {
		t.Fatalf("validation=%s, %v", raw, e)
	}
}
