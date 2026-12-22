package phonecalls_test

import (
	"errors"
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

const twilioForm = "To=%2B1+%28555%29+010-0002&From=client%3Auid-test-1&CallSid=CAtest1&CallId=call-1"

// signedCall runs the route's verifier and returns the call the shell would mint from it.
func (w *world) signedCall(t *testing.T, form string) (apix.Call, *apix.Error) {
	t.Helper()
	for _, route := range phonecalls.Unit(w.ports()).Routes {
		if route.Pattern != twimlRoute {
			continue
		}
		in := apix.Input{Body: []byte(form), Header: func(name string) string {
			if name == "X-Twilio-Signature" {
				return "signature"
			}
			return ""
		}}
		principal, refused := route.Verify(in, at())
		if refused != nil {
			return nil, refused
		}
		return apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: principal, Unit: "phone-calls", Method: "POST", Pattern: twimlRoute}), nil
	}
	t.Fatal("no TwiML route")
	return nil, nil
}

func (w *world) twiml(t *testing.T, form string) (served, error) {
	t.Helper()
	call, refused := w.signedCall(t, form)
	if refused != nil {
		return served{}, refused
	}
	return requestAs(t, w, call, "POST", twimlRoute, body(form))
}

func TestTheTwiMLRouteServesOnlyARequestTwilioSignedAndActsForTheCallerTwilioNames(t *testing.T) {
	t.Parallel()
	w := &world{plan: paid(), primary: phone, hasPrimary: true, verified: true}
	_, err := w.twiml(t, twilioForm)
	wantRefusal(t, "a signature that does not verify", err, 403, phonecalls.ReasonSignatureInvalid, `"Invalid Twilio signature"`)
	if len(w.log) != 0 {
		t.Fatalf("an unsigned request did %v", w.log)
	}
	w.signatureOK = true
	call, refused := w.signedCall(t, twilioForm)
	if refused != nil || call.Tenant() != owner || call.Principal().Class != apix.AuthSignedToken {
		t.Fatalf("the tenant is the SDK identity without its prefix: %v, %v", call, refused)
	}
}

func TestTheTwiMLDialsTheDestinationShowingTheCallersVerifiedNumber(t *testing.T) {
	t.Parallel()
	w := &world{signatureOK: true, plan: paid(), primary: "+1 (555) 010-0001", hasPrimary: true, verified: true}
	got, err := w.twiml(t, twilioForm)
	want := `<?xml version="1.0" encoding="UTF-8"?><Response><Dial callerId="+15550100001"><Number>+15550100002</Number></Dial></Response>`
	if err != nil || got.body != want || got.header["Content-Type"] != "text/xml; charset=utf-8" {
		t.Fatalf("twiml = %s %v, %v", got.body, got.header, err)
	}
	if !slices.Equal(w.log, []string{"twilio lookup " + phone}) {
		t.Fatalf("a paid plan reserves nothing: %v", w.log)
	}
	w = &world{signatureOK: true, plan: free(3), used: 1, reserved: true, primary: phone, hasPrimary: true, verified: true}
	got, err = w.twiml(t, twilioForm)
	want = `<?xml version="1.0" encoding="UTF-8"?><Response><Dial callerId="+15550100001" timeLimit="300"><Number>+15550100002</Number></Dial></Response>`
	if err != nil || got.body != want || !slices.Equal(w.log, []string{"twilio lookup " + phone, "reserve CAtest1"}) {
		t.Fatalf("a free plan reserves a slot for the call and is time limited: %s, %v, %v", got.body, err, w.log)
	}
}

func TestTheTwiMLSaysWhyItDoesNotDialAndStopsAtTheFirstReason(t *testing.T) {
	t.Parallel()
	dialling := func() *world {
		return &world{signatureOK: true, plan: free(3), used: 1, reserved: true, primary: phone, hasPrimary: true, verified: true}
	}
	for name, c := range map[string]struct {
		form   string
		change func(*world)
		say    string
		steps  []string
	}{
		"no destination":                    {"From=client%3Auid-test-1", func(*world) {}, rules.SayNoDestination, nil},
		"no caller named":                   {"To=%2B15550100002", func(*world) {}, rules.SayNoCallerID, nil},
		"the caller has no number":          {twilioForm, func(w *world) { w.hasPrimary = false }, rules.SayNoCallerID, nil},
		"the caller's record has no number": {twilioForm, func(w *world) { w.primary = "" }, rules.SayNoCallerID, nil},
		"a destination that is not E.164":   {"To=911&From=uid-test-1", func(*world) {}, rules.SayBadDestination, nil},
		"the month is used up":              {twilioForm, func(w *world) { w.used = 3 }, rules.SayLimitReached, nil},
		"a free plan with no calls":         {twilioForm, func(w *world) { w.plan = free(0) }, rules.SayLimitReached, nil},
		"a destination outside the allowlist": {twilioForm, func(w *world) {
			w.config = map[string]any{"free_plan": map[string]any{"allowed_countries": []any{"GB"}}}
		}, rules.SayDestinationBlocked, nil},
		"the caller id is gone at Twilio":    {twilioForm, func(w *world) { w.verified = false }, rules.SayCallerUnverified, []string{"twilio lookup " + phone}},
		"the slot went to a concurrent call": {twilioForm, func(w *world) { w.reserved = false }, rules.SayLimitReached, []string{"twilio lookup " + phone, "reserve CAtest1"}},
	} {
		w := dialling()
		c.change(w)
		got, err := w.twiml(t, c.form)
		if err != nil || got.body != rules.Say(c.say) {
			t.Errorf("%s: twiml = %s, %v", name, got.body, err)
		}
		if !slices.Equal(w.log, c.steps) {
			t.Errorf("%s: steps = %v, want %v", name, w.log, c.steps)
		}
	}
}

func TestTwilioAskingAgainAboutACallThatHoldsASlotIsAnsweredAsBefore(t *testing.T) {
	t.Parallel()
	// The call took the month's last slot; Twilio asks again about the same call.
	w := &world{signatureOK: true, plan: free(3), used: 3, holds: true, reserved: true, primary: phone, hasPrimary: true, verified: true}
	got, err := w.twiml(t, twilioForm)
	if err != nil || got.body != rules.Dial(phone, "+15550100002", 300) {
		t.Fatalf("the call that holds a slot is dialled: %s, %v", got.body, err)
	}
	w.holds = false
	if got, err := w.twiml(t, twilioForm); err != nil || got.body != rules.Say(rules.SayLimitReached) {
		t.Fatalf("a call that holds none is refused: %s, %v", got.body, err)
	}
	w = &world{signatureOK: true, plan: free(0), holds: true, primary: phone, hasPrimary: true, verified: true}
	if got, err := w.twiml(t, "To=%2B15550100002&From=uid-test-1"); err != nil || got.body != rules.Say(rules.SayLimitReached) {
		t.Fatalf("a request that names no call holds nothing: %s, %v", got.body, err)
	}
}

func TestTheTwiMLFailsLoudlyWhenItCannotDecide(t *testing.T) {
	t.Parallel()
	w := &world{signatureOK: true, plan: paid(), primaryErr: phonecalls.ErrNumberUnreadable}
	_, err := w.twiml(t, twilioForm)
	wantRefusal(t, "an unreadable caller id is never dialled", err, 500, phonecalls.ReasonDecryptFailed, `"Internal Server Error"`)
	w = &world{signatureOK: true, plan: paid(), primary: phone, hasPrimary: true, callerIDErr: phonecalls.ErrProviderUnavailable}
	_, err = w.twiml(t, twilioForm)
	wantRefusal(t, "a failed lookup is not read as verified", err, 500, phonecalls.ReasonProviderUnavailable, `"Internal Server Error"`)
	w = &world{signatureOK: true, plan: free(3), primary: phone, hasPrimary: true, verified: true, reserveErr: errors.New("redis down")}
	got, err := w.twiml(t, twilioForm)
	if err != nil || got.body != rules.Dial(phone, "+15550100002", 300) {
		t.Fatalf("an unreachable counter does not block the call, as in Python: %s, %v", got.body, err)
	}
}
