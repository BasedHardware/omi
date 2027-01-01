package phonecalls_test

import (
	"errors"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	verifyRoute = "/v1/phone/numbers/verify"
	checkRoute  = "/v1/phone/numbers/verify/check"
	listRoute   = "/v1/phone/numbers"
	removeRoute = "/v1/phone/numbers/{phone_number_id}"
	tokenRoute  = "/v1/phone/token"
	twimlRoute  = "/v1/phone/twiml"
)

func TestRoutesAreThePythonRoutesEachWithAFullPolicy(t *testing.T) {
	t.Parallel()
	unit := phonecalls.Unit((&world{}).ports())
	want := []string{"POST " + verifyRoute, "POST " + checkRoute, "GET " + listRoute, "DELETE " + removeRoute,
		"POST " + tokenRoute, "POST " + twimlRoute}
	var got []string
	for _, route := range unit.Routes {
		got = append(got, route.Method+" "+route.Pattern)
		policy := route.Policy
		if route.Handle == nil || len(policy.Auth) == 0 || policy.Deletion != apix.GateEnforced || policy.Timeout == "" ||
			policy.MaxBodyBytes == 0 || policy.Surface == "" || policy.DataDomain == "" || policy.RateLimit.Name == "" {
			t.Errorf("%s %s: policy is not full: %+v", route.Method, route.Pattern, policy)
		}
		signed := slices.Contains(policy.Auth, apix.AuthSignedToken)
		if signed != (route.Verify != nil) || signed != (route.Pattern == twimlRoute) {
			t.Errorf("%s: only the TwiML route is signed, and it has a verifier", route.Pattern)
		}
	}
	if unit.Name != "phone-calls" || !slices.Equal(got, want) {
		t.Fatalf("unit %q routes %v", unit.Name, got)
	}
	verify := unit.Routes[0].Policy.RateLimit
	if verify.Name != "phone_verify" || verify.Subject != apix.SubjectUID || verify.Max != 5 || verify.Outage != apix.OutageRefuse {
		t.Fatalf("the paid route is limited per account and refuses when the limiter is down: %+v", verify)
	}
}

func TestReasonsAreDeclaredOnce(t *testing.T) {
	t.Parallel()
	seen := make(map[apix.Reason]bool)
	for _, reason := range append(phonecalls.Reasons(), apix.ShellReasons()...) {
		if seen[reason] {
			t.Errorf("reason %q is declared twice, or is one of the shell's", reason)
		}
		seen[reason] = true
	}
}

func TestEveryUserRoutePassesTheAccessGateFirst(t *testing.T) {
	t.Parallel()
	for _, route := range []struct{ method, pattern string }{{"POST", verifyRoute}, {"POST", checkRoute},
		{"GET", listRoute}, {"DELETE", removeRoute}, {"POST", tokenRoute}} {
		w := &world{plan: free(0)}
		_, err := w.request(t, route.method, route.pattern, numberBody())
		wantRefusal(t, route.pattern+" on a free plan with no calls", err, 403, phonecalls.ReasonPaidPlanRequired,
			`"Phone calls require a paid subscription"`)
		w = &world{plan: free(3), used: 3}
		_, err = w.request(t, route.method, route.pattern, numberBody())
		wantRefusal(t, route.pattern+" on a used-up free plan", err, 402, phonecalls.ReasonQuotaExceeded,
			`{"error":"phone_call_quota_exceeded","monthly_limit":3,"monthly_used":3,"reset_at":1798761600}`)
		if len(w.log) != 0 {
			t.Errorf("%s: a refused request did %v", route.pattern, w.log)
		}
	}
}

func TestTheGateReadsAnUnreachableCounterAsZeroAndRefusesOnAnyOtherFailure(t *testing.T) {
	t.Parallel()
	w := &world{plan: free(3), usedErr: errors.New("redis down")}
	if _, err := w.request(t, "GET", listRoute, apix.Input{}); err != nil {
		t.Fatalf("an unreachable counter does not block a free plan with calls: %v", err)
	}
	w = &world{plan: free(3), config: map[string]any{"free_plan": map[string]any{"monthly_call_limit": "3"}}}
	_, err := w.request(t, "GET", listRoute, apix.Input{})
	wantRefusal(t, "malformed override", err, 500, phonecalls.ReasonConfigMalformed, `"Internal Server Error"`)
	boom := errors.New("store fault")
	w = &world{planErr: boom}
	if _, err := w.request(t, "GET", listRoute, apix.Input{}); !errors.Is(err, boom) {
		t.Fatalf("an error the unit does not know reaches the shell unchanged: %v", err)
	}
}

func TestVerifyRecordsItsIntentThenPlacesOneCallThenRecordsTheAnswer(t *testing.T) {
	t.Parallel()
	w := &world{plan: paid(), begun: phonecalls.Beginning{Decision: rules.Start},
		validation: phonecalls.Validation{VerificationSID: "CAtest1", PhoneNumber: phone, ValidationCode: "123456"}}
	got, err := w.request(t, "POST", verifyRoute, numberBody())
	if err != nil || got.body != `{"verification_sid":"CAtest1","phone_number":"+15550100001","validation_code":"123456","status":"pending"}` {
		t.Fatalf("verify = %s, %v", got.body, err)
	}
	if want := []string{"begin " + phone, "twilio validate " + phone, "placed"}; !slices.Equal(w.log, want) {
		t.Fatalf("steps = %v, want %v", w.log, want)
	}
}

func TestVerifyPlacesNoCallUnlessTheClaimRuleSaysStart(t *testing.T) {
	t.Parallel()
	recorded := phonecalls.Validation{VerificationSID: "CAtest1", PhoneNumber: phone, ValidationCode: "123456"}
	for name, c := range map[string]struct {
		begun  phonecalls.Beginning
		status int
		reason apix.Reason
		detail string
	}{
		"the owner already has the number": {phonecalls.Beginning{Already: true}, 409, phonecalls.ReasonNumberAlreadyVerified,
			`"Phone number already verified"`},
		"the claim is held": {phonecalls.Beginning{Decision: rules.Held}, 409, phonecalls.ReasonVerificationHeld,
			`"A verification call is already in progress for this number. Please answer the call and enter the code."`},
		"a retry of a recorded operation is replayed": {phonecalls.Beginning{Decision: rules.Replay, Result: recorded}, 0, "", ""},
	} {
		w := &world{plan: paid(), begun: c.begun}
		got, err := w.request(t, "POST", verifyRoute, numberBody())
		if c.status == 0 {
			if err != nil || !strings.Contains(got.body, `"validation_code":"123456"`) {
				t.Errorf("%s: %s, %v", name, got.body, err)
			}
		} else {
			wantRefusal(t, name, err, c.status, c.reason, c.detail)
		}
		if !slices.Equal(w.log, []string{"begin " + phone}) {
			t.Errorf("%s: steps = %v; Twilio must not be called", name, w.log)
		}
	}
}

func TestVerifyRefusesANumberThatIsNotE164BeforeAnythingIsWritten(t *testing.T) {
	t.Parallel()
	w := &world{plan: paid()}
	_, err := w.request(t, "POST", verifyRoute, body(`{"phone_number":"555-0100"}`))
	wantRefusal(t, "not E.164", err, 400, phonecalls.ReasonNumberInvalid,
		`"Phone number must be in E.164 format (e.g., +15551234567)"`)
	if len(w.log) != 0 {
		t.Fatalf("steps = %v", w.log)
	}
}

func TestVerifyWithdrawsItsIntentOnlyWhenTwilioDefinitelyDidNotAct(t *testing.T) {
	t.Parallel()
	inProgress := `"A verification call is already in progress for this number. Please answer the call and enter the code."`
	registered := `"This phone number is already registered. If you own this number and previously verified it, check your settings."`
	failed := `"Failed to start phone number verification"`
	for name, c := range map[string]struct {
		err      error
		verified bool
		status   int
		reason   apix.Reason
		detail   string
		steps    []string
	}{
		"error 21450 for a number someone verified": {phonecalls.ErrProviderAlreadyValidating, true, 409,
			phonecalls.ReasonNumberRegistered, registered, []string{"withdraw", "twilio lookup " + phone}},
		"error 21450 for a number being validated": {phonecalls.ErrProviderAlreadyValidating, false, 409,
			phonecalls.ReasonVerificationInProgress, inProgress, []string{"withdraw", "twilio lookup " + phone}},
		"a refusal withdraws the intent": {phonecalls.ErrProviderRefused, false, 500,
			phonecalls.ReasonVerificationFailed, failed, []string{"withdraw"}},
		"an unknown outcome leaves the intent standing": {phonecalls.ErrProviderUnavailable, false, 500,
			phonecalls.ReasonProviderUnavailable, failed, nil},
	} {
		w := &world{plan: paid(), begun: phonecalls.Beginning{Decision: rules.Start}, validationErr: c.err, verified: c.verified}
		_, err := w.request(t, "POST", verifyRoute, numberBody())
		wantRefusal(t, name, err, c.status, c.reason, c.detail)
		if want := append([]string{"begin " + phone, "twilio validate " + phone}, c.steps...); !slices.Equal(w.log, want) {
			t.Errorf("%s: steps = %v, want %v", name, w.log, want)
		}
	}
}

func TestCheckAsksTwilioOnlyForTheUserWhoseCallWasAccepted(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		standing phonecalls.Standing
		verified bool
		body     string
		steps    []string
	}{
		"an existing record answers at once": {phonecalls.Standing{RecordID: "pn-1"}, false,
			`{"verified":true,"phone_number_id":"pn-1"}`, nil},
		"another user's claim is not verified": {phonecalls.Standing{Claim: rules.NotMine}, true,
			`{"verified":false,"phone_number_id":null}`, nil},
		"an expired row is dropped": {phonecalls.Standing{Claim: rules.Expired}, true,
			`{"verified":false,"phone_number_id":null}`, []string{"drop"}},
		"my claim, not yet verified at Twilio": {phonecalls.Standing{Claim: rules.Mine}, false,
			`{"verified":false,"phone_number_id":null}`, []string{"twilio lookup " + phone}},
		"my claim, verified: one lookup, then the record": {phonecalls.Standing{Claim: rules.Mine}, true,
			`{"verified":true,"phone_number_id":"pn-new"}`, []string{"twilio lookup " + phone, "save " + phone}},
	} {
		w := &world{plan: paid(), standing: c.standing, verified: c.verified, saveID: "pn-new"}
		got, err := w.request(t, "POST", checkRoute, numberBody())
		if err != nil || got.body != c.body {
			t.Errorf("%s: check = %s, %v", name, got.body, err)
		}
		if want := append([]string{"standing " + phone}, c.steps...); !slices.Equal(w.log, want) {
			t.Errorf("%s: steps = %v, want %v", name, w.log, want)
		}
	}
}

func TestCheckReleasesTheCallerIDWhenTheRecordIsRefused(t *testing.T) {
	t.Parallel()
	deleting := errors.New("owner is being deleted")
	w := &world{plan: paid(), standing: phonecalls.Standing{Claim: rules.Mine}, verified: true,
		callerID: phonecalls.CallerID{SID: "PNtest1"}, saveErr: errors.Join(phonecalls.ErrRecordRefused, deleting)}
	_, err := w.request(t, "POST", checkRoute, numberBody())
	if !errors.Is(err, deleting) {
		t.Fatalf("the store's refusal reaches the shell: %v", err)
	}
	if !slices.Contains(w.log, "twilio delete PNtest1") {
		t.Fatalf("a caller id with no record is released: %v", w.log)
	}
	w = &world{plan: paid(), standing: phonecalls.Standing{Claim: rules.Mine}, verified: true, saveErr: phonecalls.ErrClaimLost}
	got, err := w.request(t, "POST", checkRoute, numberBody())
	if err != nil || got.body != `{"verified":false,"phone_number_id":null}` || slices.Contains(w.log, "twilio delete ") {
		t.Fatalf("a lost claim is simply not verified: %s, %v", got.body, err)
	}
	w = &world{plan: paid(), standing: phonecalls.Standing{Claim: rules.Mine}, callerIDErr: phonecalls.ErrProviderUnavailable}
	_, err = w.request(t, "POST", checkRoute, numberBody())
	wantRefusal(t, "a failed lookup", err, 500, phonecalls.ReasonProviderUnavailable, `"Internal Server Error"`)
	var failedLookup *apix.Error
	if !errors.As(err, &failedLookup) || string(failedLookup.Raw) != "Internal Server Error" ||
		failedLookup.Header["Content-Type"] != "text/plain; charset=utf-8" {
		t.Fatalf("a failed lookup serves the plain-text error: %v", err)
	}
}

func TestListServesTheWireModelAndEveryStoreRefusalHasAReason(t *testing.T) {
	t.Parallel()
	name := "Home"
	w := &world{plan: paid(), numbers: []phonecalls.Number{
		{ID: "pn-1", PhoneNumber: phone, FriendlyName: &name, VerifiedAt: "2026-12-10T21:38:49+00:00", IsPrimary: true},
		{ID: "pn-2", PhoneNumber: "+15550100002", VerifiedAt: "2026-12-10T21:38:49.5+00:00"}}}
	got, err := w.request(t, "GET", listRoute, apix.Input{})
	want := `{"numbers":[{"id":"pn-1","phone_number":"+15550100001","friendly_name":"Home","verified_at":"2026-12-10T21:38:49+00:00","is_primary":true},` +
		`{"id":"pn-2","phone_number":"+15550100002","friendly_name":null,"verified_at":"2026-12-10T21:38:49.5+00:00","is_primary":false}]}`
	if err != nil || got.body != want {
		t.Fatalf("list = %s, %v", got.body, err)
	}
	if got, err := (&world{plan: paid()}).request(t, "GET", listRoute, apix.Input{}); err != nil || got.body != `{"numbers":[]}` {
		t.Fatalf("no numbers is an empty list: %s, %v", got.body, err)
	}
	for failure, reason := range map[error]apix.Reason{phonecalls.ErrNumberUnreadable: phonecalls.ReasonDecryptFailed,
		phonecalls.ErrNumberMalformed: phonecalls.ReasonNumberMalformed, phonecalls.ErrNumbersOverflow: phonecalls.ReasonNumbersOverflow} {
		_, err := (&world{plan: paid(), numbersErr: failure}).request(t, "GET", listRoute, apix.Input{})
		wantRefusal(t, string(reason), err, 500, reason, `"Internal Server Error"`)
	}
}

func TestRemoveDeletesAtTwilioFirstAndKeepsTheRecordWhenThatFails(t *testing.T) {
	t.Parallel()
	in := apix.Input{Path: func(string) string { return "pn-1" }}
	w := &world{plan: paid(), record: phonecalls.Record{ID: "pn-1", ProviderSID: "PNtest1"}}
	got, err := w.request(t, "DELETE", removeRoute, in)
	if err != nil || got.body != `{"success":true}` || !slices.Equal(w.log, []string{"twilio delete PNtest1", "delete record pn-1"}) {
		t.Fatalf("remove = %s, %v, %v", got.body, err, w.log)
	}
	w = &world{plan: paid(), record: phonecalls.Record{ID: "pn-1", ProviderSID: "PNtest1"}, deleteErr: phonecalls.ErrProviderUnavailable}
	_, err = w.request(t, "DELETE", removeRoute, in)
	wantRefusal(t, "Twilio failed", err, 503, phonecalls.ReasonRemoveFailed, `"Could not remove the phone number. Please try again."`)
	if slices.Contains(w.log, "delete record pn-1") {
		t.Fatal("the record stays while Twilio still has the caller id")
	}
	w = &world{plan: paid(), record: phonecalls.Record{ID: "pn-1"}}
	if _, err = w.request(t, "DELETE", removeRoute, in); err != nil || !slices.Equal(w.log, []string{"delete record pn-1"}) {
		t.Fatalf("a record with no sid is deleted without asking Twilio: %v, %v", err, w.log)
	}
	w = &world{plan: paid(), recordErr: phonecalls.ErrNumberNotFound}
	_, err = w.request(t, "DELETE", removeRoute, in)
	wantRefusal(t, "missing", err, 404, phonecalls.ReasonNumberNotFound, `"Phone number not found"`)
}

func TestTokenNeedsAVerifiedNumberAndNamesTheCallerAsIdentity(t *testing.T) {
	t.Parallel()
	w := &world{plan: paid(), primary: phone, hasPrimary: true, token: "jwt"}
	got, err := w.request(t, "POST", tokenRoute, apix.Input{})
	if err != nil || got.body != `{"access_token":"jwt:uid-test-1","ttl":3600,"identity":"uid-test-1"}` {
		t.Fatalf("token = %s, %v", got.body, err)
	}
	_, err = (&world{plan: paid()}).request(t, "POST", tokenRoute, apix.Input{})
	wantRefusal(t, "no number", err, 400, phonecalls.ReasonNoVerifiedNumber, `"No verified phone number found. Verify a number first."`)
	_, err = (&world{plan: paid(), hasPrimary: true, tokenErr: errors.New("x")}).request(t, "POST", tokenRoute, apix.Input{})
	wantRefusal(t, "mint failed", err, 500, phonecalls.ReasonTokenFailed, `"Failed to generate phone access token"`)
	_, err = (&world{plan: paid(), primaryErr: phonecalls.ErrNumberUnreadable}).request(t, "POST", tokenRoute, apix.Input{})
	wantRefusal(t, "unreadable number", err, 500, phonecalls.ReasonDecryptFailed, `"Internal Server Error"`)
}

func TestARefusedRequestBodyIs422WithItsLocationAndType(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		body   string
		reason apix.Reason
		detail string
	}{
		"no body":            {``, apix.ReasonInvalidRequest, `[{"type":"missing","loc":["body"],"msg":"Field required","input":null}]`},
		"a missing field":    {`{}`, apix.ReasonInvalidRequest, `[{"type":"missing","loc":["body","phone_number"],"msg":"Field required","input":{}}]`},
		"a number, not text": {`{"phone_number":1}`, apix.ReasonInvalidRequest, `[{"type":"string_type","loc":["body","phone_number"],"msg":"Input should be a valid string","input":1}]`},
		"array":              {`[]`, apix.ReasonInvalidRequest, `[{"type":"model_attributes_type","loc":["body"],"msg":"Input should be a valid dictionary or object to extract fields from","input":[]}]`},
		"not JSON":           {`{"phone_number":`, apix.ReasonBadJSON, ""},
	} {
		for _, pattern := range []string{verifyRoute, checkRoute} {
			w := &world{plan: paid()}
			_, err := w.request(t, "POST", pattern, body(c.body))
			refusal, detail := refusalOf(t, err)
			if refusal.Status != 422 || refusal.Reason != c.reason || (c.detail != "" && detail != c.detail) || len(w.log) != 0 {
				t.Errorf("%s on %s: %d %s %s, steps %v", name, pattern, refusal.Status, refusal.Reason, detail, w.log)
			}
		}
	}
}
