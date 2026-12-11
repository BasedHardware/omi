package twilio_test

import (
	"net/http"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/twilio"
)

func client(t *testing.T, webhookURL string) *twilio.Client {
	t.Helper()
	cfg := config(twilio.DefaultBaseURL)
	cfg.WebhookURL = webhookURL
	c, err := twilio.New(cfg, &http.Transport{})
	if err != nil {
		t.Fatal(err)
	}
	return c
}

func twilioForm() map[string]string {
	return map[string]string{"To": "+15550100002", "From": "client:uid-test-1",
		"CallSid": "CA00000000000000000000000000000001", "CallId": "call-1", "AccountSid": "ACtest"}
}

// Every expected signature was computed by the Twilio SDK's RequestValidator (twilio 9.5.0)
// with the same token, URL and fields.
func TestValidSignatureAcceptsWhatTheTwilioSDKSigns(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		webhook, signature string
		fields             map[string]string
	}{
		"the URL as configured":                {webhook, "NeJPggBFfSFJ98+RwuR/BzdvyHU=", twilioForm()},
		"a URL with a port, signed without it": {"https://api.example.test:8443/v1/phone/twiml", "NeJPggBFfSFJ98+RwuR/BzdvyHU=", twilioForm()},
		"a URL with a port, signed with it":    {"https://api.example.test:8443/v1/phone/twiml", "pzC7g6i1kwr5wnGy3ycWrEBoBg8=", twilioForm()},
		"no fields":                            {webhook, "2PS/fXQehSmpYSoCJVLwTbFPy3I=", map[string]string{}},
		"fields outside ASCII":                 {webhook, "AkJsMDcReOzA5y287dP7RUAJxeM=", map[string]string{"To": "+15550100002", "Note": "héllo wörld"}},
	} {
		if !client(t, c.webhook).ValidSignature(c.fields, c.signature) {
			t.Errorf("%s: the SDK's signature was refused", name)
		}
	}
}

func TestValidSignatureRefusesAnythingElse(t *testing.T) {
	t.Parallel()
	const good = "NeJPggBFfSFJ98+RwuR/BzdvyHU="
	changed := twilioForm()
	changed["To"] = "+15550100003"
	added := twilioForm()
	added["Extra"] = "1"
	for name, c := range map[string]struct {
		webhook, signature string
		fields             map[string]string
	}{
		"no signature":                      {webhook, "", twilioForm()},
		"a signature of another token":      {webhook, "4V5RM0vpB+FLIZrIyvzG+aQ/Ecg=", twilioForm()},
		"a changed field":                   {webhook, good, changed},
		"an added field":                    {webhook, good, added},
		"no fields at all":                  {webhook, good, nil},
		"the same form sent to another URL": {"https://other.example.test/v1/phone/twiml", good, twilioForm()},
		"the same form over plain http":     {"http://api.example.test/v1/phone/twiml", good, twilioForm()},
		"a signature with a different case": {webhook, "nejpggbffsfj98+rwur/bzdvyhu=", twilioForm()},
		"a truncated signature":             {webhook, good[:10], twilioForm()},
	} {
		if client(t, c.webhook).ValidSignature(c.fields, c.signature) {
			t.Errorf("%s: accepted", name)
		}
	}
}

// The expected token was minted by the Twilio SDK (AccessToken with a VoiceGrant, twilio
// 9.5.0, PyJWT) with the same credentials at the same second.
func TestAccessTokenIsTheTokenTheTwilioSDKMints(t *testing.T) {
	t.Parallel()
	const want = "eyJhbGciOiJIUzI1NiIsImN0eSI6InR3aWxpby1mcGE7dj0xIiwidHlwIjoiSldUIn0." +
		"eyJqdGkiOiJTS3Rlc3QwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMC0xNzk2OTM4NzI5IiwiZ3JhbnRzIjp7InZvaWNlIjp7Im91dGdvaW5nIjp7ImFwcGxpY2F0aW9uX3NpZCI6IkFQdGVzdDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwIn19LCJpZGVudGl0eSI6InVpZC10ZXN0LTEifSwiaXNzIjoiU0t0ZXN0MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAiLCJleHAiOjE3OTY5NDIzMjksIm5iZiI6MTc5NjkzODcyOSwic3ViIjoiQUN0ZXN0MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAifQ." +
		"P5fzLAex2qTNIGI4kGYu77VyuHxcwiudlzmVHR9Ujts"
	got, err := client(t, webhook).AccessToken(owner, time.Unix(1796938729, 999))
	if err != nil || got != want {
		t.Fatalf("AccessToken = %s, %v", got, err)
	}
	other, err := client(t, webhook).AccessToken("uid-test-2", time.Unix(1796938729, 0))
	if err != nil || other == want {
		t.Fatalf("another identity gets another token: %v", err)
	}
}
