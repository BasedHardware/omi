package users

import (
	"encoding/json"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestRoutePolicies(t *testing.T) {
	t.Parallel()
	apitest.CheckPolicies(t, Unit(Ports{}))
}

func TestGrantRequiresDisclosure(t *testing.T) {
	t.Parallel()
	_, err := decodeConsent(apix.Input{Body: []byte(`{"enabled":true}`)})
	if err == nil || err.Reason != reasonDisclosure {
		t.Fatalf("grant refusal = %v", err)
	}
}

func TestConsentBooleanInputs(t *testing.T) {
	t.Parallel()
	enabled, err := decodeConsent(apix.Input{Body: []byte(`{"enabled":"yes","disclosure_accepted":1}`)})
	if !enabled || err != nil {
		t.Fatalf("grant: %v %v", enabled, err)
	}
	for _, body := range []string{`{"enabled":false,"disclosure_accepted":null}`, `{"ENABLED":true,"DISCLOSURE_ACCEPTED":true}`, `{"enabled":"on","disclosure_accepted":"off"}`} {
		if _, err := decodeConsent(apix.Input{Body: []byte(body)}); err == nil {
			t.Errorf("accepted %s", body)
		}
	}
}

func TestConsentExpiresAtBoundary(t *testing.T) {
	t.Parallel()
	now := time.Unix(1000, 0)
	c := Consent{Status: "granted", Purpose: locationPurpose, Providers: providers(), GrantedAt: now.Add(-time.Hour), ExpiresAt: now}
	if consentAnswer(c, now)["enabled"] != false || consentAnswer(c, now.Add(-time.Second))["enabled"] != true {
		t.Fatal("consent must expire at the exact expiry time")
	}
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
