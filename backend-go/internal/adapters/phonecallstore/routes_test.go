package phonecallstore_test

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/phonecallstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// twilioStub stands in for the Twilio adapter: it records every call that would leave the
// process and answers from what the test set. The adapter itself is tested against a
// loopback HTTP stub in internal/adapters/twilio.
type twilioStub struct {
	mu          sync.Mutex
	calls       []string
	validateErr error
	verified    bool
}

func (s *twilioStub) note(call string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.calls = append(s.calls, call)
}

func (s *twilioStub) seen() []string {
	s.mu.Lock()
	defer s.mu.Unlock()
	return slices.Clone(s.calls)
}

func (s *twilioStub) count(prefix string) int {
	n := 0
	for _, call := range s.seen() {
		if strings.HasPrefix(call, prefix) {
			n++
		}
	}
	return n
}

func (s *twilioStub) StartValidation(_ context.Context, _ apix.Call, number string) (phonecalls.Validation, error) {
	s.note("validate " + number)
	if s.validateErr != nil {
		return phonecalls.Validation{}, s.validateErr
	}
	return phonecalls.Validation{VerificationSID: "CAtest1", PhoneNumber: number, ValidationCode: "123456"}, nil
}

func (s *twilioStub) CallerID(_ context.Context, _ apix.Call, number string) (phonecalls.CallerID, bool, error) {
	s.note("lookup " + number)
	if !s.verified {
		return phonecalls.CallerID{}, false, nil
	}
	return phonecalls.CallerID{SID: "PNtest1", FriendlyName: &number}, true, nil
}

func (s *twilioStub) DeleteCallerID(_ context.Context, _ apix.Call, sid string) error {
	s.note("delete " + sid)
	return nil
}

func (s *twilioStub) AccessToken(identity string, now time.Time) (string, error) {
	return "token-for-" + identity + "-at-" + now.UTC().Format(time.RFC3339), nil
}

func (s *twilioStub) ValidSignature(_ map[string]string, signature string) bool {
	return signature == "good"
}

// fixedPlan stands in for the billing unit's Entitlements adapter.
type fixedPlan rules.Plan

func (p fixedPlan) Plan(context.Context, apix.Call) (rules.Plan, error) { return rules.Plan(p), nil }

func paidPlan() fixedPlan { return fixedPlan{Profile: rules.ProfilePaid} }

func freePlan(limit int64) fixedPlan {
	seconds := int64(300)
	return fixedPlan{Profile: rules.ProfileFree, Defaults: rules.Limits{MonthlyCalls: &limit, MaxDurationSeconds: &seconds}}
}

// app is the unit over the real store and counter, with Twilio and the plan stood in.
type app struct {
	bench
	twilio *twilioStub
	unit   apix.Unit
	uid    string
}

// serve builds the unit for a user no other test shares, so tests can share one Redis.
func serve(t *testing.T, plan phonecalls.Entitlements) app {
	t.Helper()
	b := open(t)
	twilio := &twilioStub{}
	usage := phonecallstore.NewUsage(redistest.Open(t, os.Getenv))
	return app{bench: b, twilio: twilio, uid: redistest.Unique(t, "uid-test-"), unit: phonecalls.Unit(phonecalls.Ports{
		Numbers: b.store, Claims: b.store, Overrides: b.store, Usage: usage, Provider: twilio, Signer: twilio,
		Entitlements: plan, Clock: clock.Fixed{T: at()}})}
}

func (a app) user(t *testing.T, idempotencyKey string) apix.Call {
	t.Helper()
	return apix.CallForTest(t, apix.TestCall{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: a.uid},
		IdempotencyKey: idempotencyKey, Unit: "phone-calls", Method: "POST", Pattern: "/v1/phone/numbers/verify"})
}

type streamed struct{ data []byte }

func (s *streamed) Write(p []byte) (int, error) { s.data = append(s.data, p...); return len(p), nil }
func (s *streamed) Flush() error                { return nil }

// request calls a route as the shell does and returns the response body as text.
func (a app) request(t *testing.T, call apix.Call, method, pattern, id, body string) (string, error) {
	t.Helper()
	in := apix.Input{Body: []byte(body), Path: func(string) string { return id }, Header: func(string) string { return "" }}
	for _, route := range a.unit.Routes {
		if route.Method != method || route.Pattern != pattern {
			continue
		}
		out, err := route.Handle(t.Context(), call, in)
		if out.Stream != nil {
			var written streamed
			if streamErr := out.Stream(t.Context(), &written); streamErr != nil {
				t.Fatal(streamErr)
			}
			return string(written.data), err
		}
		raw, marshalErr := json.Marshal(out.Body)
		if marshalErr != nil {
			t.Fatal(marshalErr)
		}
		return string(raw), err
	}
	t.Fatalf("no route %s %s", method, pattern)
	return "", nil
}

// twiml sends Twilio's callback through the route's verifier and then its handler.
func (a app) twiml(t *testing.T, signature, form string) (string, error) {
	t.Helper()
	for _, route := range a.unit.Routes {
		if route.Verify == nil {
			continue
		}
		principal, refused := route.Verify(apix.Input{Body: []byte(form), Header: func(string) string { return signature }}, at())
		if refused != nil {
			return "", refused
		}
		call := apix.CallForTest(t, apix.TestCall{Principal: principal, Unit: "phone-calls", Method: route.Method, Pattern: route.Pattern})
		return a.request(t, call, route.Method, route.Pattern, "", form)
	}
	t.Fatal("no signed route")
	return "", nil
}

func refusalOf(err error) (int, apix.Reason, any) {
	var refusal *apix.Error
	if !errors.As(err, &refusal) {
		return 0, "", nil
	}
	return refusal.Status, refusal.Reason, refusal.Detail
}

const (
	verifyBody  = `{"phone_number":"+15550100001"}`
	verifyRoute = "/v1/phone/numbers/verify"
	checkRoute  = "/v1/phone/numbers/verify/check"
	listRoute   = "/v1/phone/numbers"
	inProgress  = "A verification call is already in progress for this number. Please answer the call and enter the code."
)

func TestANumberIsVerifiedListedUsedAndRemovedThroughTheRoutes(t *testing.T) {
	t.Parallel()
	a := serve(t, paidPlan())
	a.put(t, "users/"+a.uid, map[string]any{"data_protection_level": "standard"})
	call := a.user(t, "")
	body, err := a.request(t, call, "POST", verifyRoute, "", verifyBody)
	if err != nil || body != `{"verification_sid":"CAtest1","phone_number":"+15550100001","validation_code":"123456","status":"pending"}` {
		t.Fatalf("verify = %s, %v", body, err)
	}
	if body, err := a.request(t, call, "POST", checkRoute, "", verifyBody); err != nil || body != `{"verified":false,"phone_number_id":null}` {
		t.Fatalf("a poll before the code was entered: %s, %v", body, err)
	}
	if _, err := a.request(t, call, "POST", "/v1/phone/token", "", ""); statusOf(err) != 400 {
		t.Fatalf("no token before a number is verified: %v", err)
	}
	a.twilio.verified = true
	if body, err := a.request(t, call, "POST", checkRoute, "", verifyBody); err != nil || body != `{"verified":true,"phone_number_id":"pn-new-1"}` {
		t.Fatalf("a poll after: %s, %v", body, err)
	}
	if body, err := a.request(t, call, "POST", checkRoute, "", verifyBody); err != nil || body != `{"verified":true,"phone_number_id":"pn-new-1"}` || a.twilio.count("lookup") != 2 {
		t.Fatalf("a later poll answers from the record without asking Twilio: %s, %v, %v", body, err, a.twilio.seen())
	}
	want := `{"numbers":[{"id":"pn-new-1","phone_number":"+15550100001","friendly_name":"+15550100001",` +
		`"verified_at":"2026-12-10T21:38:49.123456+00:00","is_primary":true}]}`
	if body, err := a.request(t, call, "GET", listRoute, "", ""); err != nil || body != want {
		t.Fatalf("list = %s, %v", body, err)
	}
	if _, err := a.request(t, call, "POST", verifyRoute, "", verifyBody); statusOf(err) != 409 || a.twilio.count("validate") != 1 {
		t.Fatalf("a verified number is not verified again: %v", err)
	}
	wantToken := `{"access_token":"token-for-` + a.uid + `-at-2026-12-10T21:38:49Z","ttl":3600,"identity":"` + a.uid + `"}`
	if body, err := a.request(t, call, "POST", "/v1/phone/token", "", ""); err != nil || body != wantToken {
		t.Fatalf("token = %s, %v", body, err)
	}
	form := "To=%2B15550100002&From=client%3A" + a.uid + "&CallSid=CAtest9"
	wantDial := `<?xml version="1.0" encoding="UTF-8"?><Response><Dial callerId="+15550100001"><Number>+15550100002</Number></Dial></Response>`
	if body, err := a.twiml(t, "good", form); err != nil || body != wantDial {
		t.Fatalf("twiml = %s, %v", body, err)
	}
	if _, err := a.twiml(t, "forged", form); statusOf(err) != 403 {
		t.Fatalf("a callback Twilio did not sign is refused: %v", err)
	}
	if body, err := a.request(t, call, "DELETE", "/v1/phone/numbers/{phone_number_id}", "pn-new-1", ""); err != nil ||
		body != `{"success":true}` || a.twilio.count("delete PNtest1") != 1 {
		t.Fatalf("remove = %s, %v", body, err)
	}
	if body, err := a.request(t, call, "GET", listRoute, "", ""); err != nil || body != `{"numbers":[]}` {
		t.Fatalf("after removal: %s, %v", body, err)
	}
	if _, err := a.request(t, call, "DELETE", "/v1/phone/numbers/{phone_number_id}", "pn-new-1", ""); statusOf(err) != 404 {
		t.Fatalf("removing it again: %v", err)
	}
}

func statusOf(err error) int {
	status, _, _ := refusalOf(err)
	return status
}

func TestARetriedVerifyWithTheSameIdempotencyKeyCallsTwilioOnce(t *testing.T) {
	t.Parallel()
	a := serve(t, paidPlan())
	first, err := a.request(t, a.user(t, "key-1"), "POST", verifyRoute, "", verifyBody)
	if err != nil {
		t.Fatal(err)
	}
	again, err := a.request(t, a.user(t, "key-1"), "POST", verifyRoute, "", verifyBody)
	if err != nil || again != first || a.twilio.count("validate") != 1 {
		t.Fatalf("the retry is answered from the record and pays nothing: %s, %v, %v", again, err, a.twilio.seen())
	}
	if _, err := a.request(t, a.user(t, "key-2"), "POST", verifyRoute, "", verifyBody); err != nil || a.twilio.count("validate") != 2 {
		t.Fatalf("a new request by the same user is a new call: %v, %v", err, a.twilio.seen())
	}
	if _, err := a.request(t, a.user(t, ""), "POST", verifyRoute, "", verifyBody); err != nil || a.twilio.count("validate") != 3 {
		t.Fatalf("a request with no key is its own operation: %v", err)
	}
}

func TestAVerifyWhoseOutcomeAtTwilioIsUnknownIsHeldNotPaidAgain(t *testing.T) {
	t.Parallel()
	a := serve(t, paidPlan())
	a.twilio.validateErr = phonecalls.ErrProviderUnavailable
	_, err := a.request(t, a.user(t, "key-1"), "POST", verifyRoute, "", verifyBody)
	if status, reason, detail := refusalOf(err); status != 500 || reason != phonecalls.ReasonProviderUnavailable ||
		detail != "Failed to start phone number verification" {
		t.Fatalf("first attempt: %v", err)
	}
	row := a.read(t, pendingPath())
	if _, isClaim := row["uid"]; isClaim || row["claimant"] != a.uid {
		t.Fatalf("the intent stays, and is not a claim: %v", row)
	}
	a.twilio.validateErr = nil
	_, err = a.request(t, a.user(t, "key-1"), "POST", verifyRoute, "", verifyBody)
	if status, reason, detail := refusalOf(err); status != 409 || reason != phonecalls.ReasonVerificationHeld || detail != inProgress ||
		a.twilio.count("validate") != 1 {
		t.Fatalf("the retry is held without a second call: %v, %v", err, a.twilio.seen())
	}
	if body, err := a.request(t, a.user(t, ""), "POST", checkRoute, "", verifyBody); err != nil ||
		body != `{"verified":false,"phone_number_id":null}` || a.twilio.count("lookup") != 0 {
		t.Fatalf("an intent that was never accepted cannot complete: %s, %v", body, err)
	}
}

func TestAVerifyTwilioRefusedWithdrawsItsIntent(t *testing.T) {
	t.Parallel()
	a := serve(t, paidPlan())
	a.twilio.validateErr, a.twilio.verified = phonecalls.ErrProviderAlreadyValidating, true
	_, err := a.request(t, a.user(t, "key-1"), "POST", verifyRoute, "", verifyBody)
	if status, reason, _ := refusalOf(err); status != 409 || reason != phonecalls.ReasonNumberRegistered || a.Exists(t, pendingPath()) {
		t.Fatalf("error 21450: %v", err)
	}
	if body, err := a.request(t, a.user(t, ""), "POST", checkRoute, "", verifyBody); err != nil || body != `{"verified":false,"phone_number_id":null}` {
		t.Fatalf("a number someone else verified cannot be claimed by asking: %s, %v", body, err)
	}
}

func TestAnotherUsersVerifyIsHeldWithoutCallingTwilio(t *testing.T) {
	t.Parallel()
	a := serve(t, paidPlan())
	a.pythonPending(t, "uid-test-someone-else", time.Minute)
	_, err := a.request(t, a.user(t, ""), "POST", verifyRoute, "", verifyBody)
	if status, reason, detail := refusalOf(err); status != 409 || reason != phonecalls.ReasonVerificationHeld || detail != inProgress ||
		len(a.twilio.seen()) != 0 || a.read(t, pendingPath())["uid"] != "uid-test-someone-else" {
		t.Fatalf("held: %v, %v", err, a.twilio.seen())
	}
	a.pythonPending(t, "uid-test-someone-else", 301*time.Second)
	if _, err := a.request(t, a.user(t, ""), "POST", verifyRoute, "", verifyBody); err != nil || a.twilio.count("validate") != 1 {
		t.Fatalf("an expired claim is replaced: %v", err)
	}
}

func TestACheckForAnOwnerWhoseDeletionStartedReleasesTheCallerID(t *testing.T) {
	t.Parallel()
	a := serve(t, paidPlan())
	call := a.user(t, "")
	a.pythonPending(t, a.uid, time.Minute)
	a.twilio.verified = true
	// The deletion marker lands after the request's reads and before its record write.
	gate := &markOnLookup{twilioStub: a.twilio, mark: func() { a.Mark(t, a.uid, map[string]any{"wipe_status": "wiping"}) }}
	unit := phonecalls.Unit(phonecalls.Ports{Numbers: a.store, Claims: a.store, Overrides: a.store,
		Usage: phonecallstore.NewUsage(redistest.Open(t, os.Getenv)), Provider: gate, Signer: a.twilio,
		Entitlements: paidPlan(), Clock: clock.Fixed{T: at()}})
	in := apix.Input{Body: []byte(verifyBody)}
	_, err := unit.Routes[1].Handle(t.Context(), call, in)
	if !errors.Is(err, docstore.ErrOwnerDeleting) || a.twilio.count("delete PNtest1") != 1 {
		t.Fatalf("the store's refusal reaches the shell and the caller id is released: %v, %v", err, a.twilio.seen())
	}
	all, listErr := a.Raw.Collection("users/" + a.uid + "/phone_numbers").Documents(t.Context()).GetAll()
	if listErr != nil || len(all) != 0 {
		t.Fatalf("no record was written: %d, %v", len(all), listErr)
	}
}

// markOnLookup runs mark when Twilio is asked about a number, which is between a check's
// reads and its write.
type markOnLookup struct {
	*twilioStub
	mark func()
}

func (m *markOnLookup) CallerID(ctx context.Context, call apix.Call, number string) (phonecalls.CallerID, bool, error) {
	m.mark()
	return m.twilioStub.CallerID(ctx, call, number)
}

func TestTheAccessGateReadsThePlanTheStoredOverrideAndTheMonthsCounter(t *testing.T) {
	t.Parallel()
	a := serve(t, freePlan(0))
	call := a.user(t, "")
	_, err := a.request(t, call, "GET", listRoute, "", "")
	if status, reason, _ := refusalOf(err); status != 403 || reason != phonecalls.ReasonPaidPlanRequired {
		t.Fatalf("the catalog's free plan has no calls: %v", err)
	}
	a.put(t, "phone_call_config/default", map[string]any{"free_plan": map[string]any{"monthly_call_limit": int64(1)}})
	body, err := a.request(t, call, "GET", listRoute, "", "")
	if err != nil || body != `{"numbers":[]}` {
		t.Fatalf("the stored override opens the free plan: %s, %v", body, err)
	}
	a.number2(t, a.uid, "a", phone)
	form := "To=%2B15550100002&From=client%3A" + a.uid + "&CallSid=" + a.uid + "-call-1"
	a.twilio.verified = true
	wantDial := `<?xml version="1.0" encoding="UTF-8"?><Response><Dial callerId="+15550100001" timeLimit="300"><Number>+15550100002</Number></Dial></Response>`
	if body, err = a.twiml(t, "good", form); err != nil || body != wantDial {
		t.Fatalf("the one free call: %s, %v", body, err)
	}
	_, err = a.request(t, call, "GET", listRoute, "", "")
	status, reason, detail := refusalOf(err)
	raw, marshalErr := json.Marshal(detail)
	if marshalErr != nil || status != 402 || reason != phonecalls.ReasonQuotaExceeded ||
		string(raw) != `{"error":"phone_call_quota_exceeded","monthly_limit":1,"monthly_used":1,"reset_at":1798761600}` {
		t.Fatalf("after it, the month is used up: %d %s %s", status, reason, raw)
	}
}

// number2 seeds a standard record for any owner.
func (b bench) number2(t *testing.T, uid, id, number string) {
	t.Helper()
	b.put(t, numberPath(uid, id), map[string]any{"id": id, "phone_number": number, "friendly_name": nil, "twilio_sid": "PN" + id,
		"verified_at": "2026-12-01T10:00:00+00:00", "is_primary": true, "data_protection_level": "standard"})
}

func TestTheTwiMLRouteSpendsOneSlotPerCallHoweverOftenTwilioAsks(t *testing.T) {
	t.Parallel()
	a := serve(t, freePlan(2))
	a.number2(t, a.uid, "a", phone)
	a.twilio.verified = true
	form := func(call string) string {
		return "To=%2B15550100002&From=client%3A" + a.uid + "&CallSid=" + a.uid + call
	}
	dials := func(body string) bool { return strings.Contains(body, "<Dial ") }
	for _, step := range []struct {
		call string
		dial bool
	}{{"-1", true}, {"-1", true}, {"-1", true}, {"-2", true}, {"-3", false}, {"-3", false}, {"-1", true}, {"-2", true}} {
		body, err := a.twiml(t, "good", form(step.call))
		if err != nil || dials(body) != step.dial {
			t.Fatalf("call %s: %s, %v", step.call, body, err)
		}
		if !step.dial && body != rules.Say(rules.SayLimitReached) {
			t.Fatalf("call %s is told the limit is reached: %s", step.call, body)
		}
	}
	client := redistest.Open(t, os.Getenv)
	used, ok, err := client.Get(t.Context(), rules.UsageKey(a.uid, at()))
	if err != nil || !ok || used != "2" {
		t.Fatalf("two calls spent two slots, whatever the repeats: %q, %v", used, err)
	}
}

func TestUntilPlansArePortedEveryUserRouteIsRefusedWithADeclaredReason(t *testing.T) {
	t.Parallel()
	a := serve(t, phonecallstore.UnportedPlans{})
	_, err := a.request(t, a.user(t, ""), "GET", listRoute, "", "")
	if status, reason, _ := refusalOf(err); status != 500 || reason != phonecalls.ReasonPlansUnported {
		t.Fatalf("list: %v", err)
	}
	_, err = a.request(t, a.user(t, ""), "POST", verifyRoute, "", verifyBody)
	if status, reason, _ := refusalOf(err); status != 500 || reason != phonecalls.ReasonPlansUnported || len(a.twilio.seen()) != 0 {
		t.Fatalf("verify: %v", err)
	}
}

func TestTheCounterReadsMissingAndUnreadableValuesAsZeroAndGivesBackASlotPastTheLimit(t *testing.T) {
	t.Parallel()
	client := redistest.Open(t, os.Getenv)
	usage := phonecallstore.NewUsage(client)
	uid := redistest.Unique(t, "uid-test-")
	call := apix.CallForTest(t, apix.TestCall{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: uid}})
	key := rules.UsageKey(uid, at())
	if count, err := usage.Count(t.Context(), call, at()); err != nil || count != 0 {
		t.Fatalf("no key: %d, %v", count, err)
	}
	if err := client.SetEX(t.Context(), key, "not a number", time.Minute); err != nil {
		t.Fatal(err)
	}
	if count, err := usage.Count(t.Context(), call, at()); err != nil || count != 0 {
		t.Fatalf("an unreadable value: %d, %v", count, err)
	}
	if _, err := client.Del(t.Context(), key); err != nil {
		t.Fatal(err)
	}
	for i, want := range []bool{true, true, false, false} {
		// No call sid: every request is its own reservation, as in Python.
		if got, err := usage.Reserve(t.Context(), call, "", 2, at()); err != nil || got != want {
			t.Fatalf("reservation %d = %v, %v", i+1, got, err)
		}
	}
	count, err := usage.Count(t.Context(), call, at())
	ttl, exists, expires, ttlErr := client.TTL(t.Context(), key)
	if err != nil || count != 2 || ttlErr != nil || !exists || !expires || ttl > rules.UsageTTL || ttl < rules.UsageTTL-time.Minute {
		t.Fatalf("the refused slots were given back and the key expires in 40 days: %d, %v, %v", count, ttl, ttlErr)
	}
}

func TestConcurrentRetriesOfARefusedCallNeverHoldASlot(t *testing.T) {
	t.Parallel()
	usage := phonecallstore.NewUsage(redistest.Open(t, os.Getenv))
	uid := redistest.Unique(t, "uid-test-")
	call := apix.CallForTest(t, apix.TestCall{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: uid}})
	ctx := t.Context()
	if ok, err := usage.Reserve(ctx, call, "", 1, at()); err != nil || !ok {
		t.Fatalf("fill quota: %v, %v", ok, err)
	}
	sid := redistest.Unique(t, "call-")
	start := make(chan struct{})
	const retries = 32
	done := make(chan struct{}, retries)
	for range retries {
		go func() {
			<-start
			if ok, err := usage.Reserve(ctx, call, sid, 1, at()); err != nil || ok {
				t.Errorf("over quota: %v, %v", ok, err)
			}
			done <- struct{}{}
		}()
	}
	close(start)
	for range retries {
		<-done
	}
	if held, err := usage.Holds(ctx, call, sid); err != nil || held {
		t.Fatalf("refused call holds slot: %v, %v", held, err)
	}
}
