package users

import (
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
