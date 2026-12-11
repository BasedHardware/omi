package phonecalls_test

import (
	"context"
	"encoding/json"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

const (
	owner = "uid-test-1"
	phone = "+15550100001"
)

func at() time.Time { return time.Date(2026, 12, 10, 21, 38, 49, 0, time.UTC) }

// world is every port of the unit as one scripted stand-in. It records the calls that
// leave the process in order, so a test can assert what was done and what was not.
type world struct {
	log []string

	plan       rules.Plan
	planErr    error
	config     map[string]any
	used       int64
	usedErr    error
	reserved   bool
	holds      bool
	reserveErr error

	begun     phonecalls.Beginning
	beginErr  error
	placedErr error
	standing  phonecalls.Standing
	saveID    string
	saveErr   error

	numbers    []phonecalls.Number
	numbersErr error
	primary    string
	hasPrimary bool
	primaryErr error
	record     phonecalls.Record
	recordErr  error

	validation    phonecalls.Validation
	validationErr error
	callerID      phonecalls.CallerID
	verified      bool
	callerIDErr   error
	deleteErr     error

	token       string
	tokenErr    error
	signatureOK bool
}

func paid() rules.Plan { return rules.Plan{Profile: rules.ProfilePaid} }

func free(limit int64) rules.Plan {
	return rules.Plan{Profile: rules.ProfileFree, Defaults: rules.Limits{MonthlyCalls: new(int64(limit)), MaxDurationSeconds: new(int64(300))}}
}

func (w *world) note(entry string) { w.log = append(w.log, entry) }

func (w *world) Plan(context.Context, apix.Call) (rules.Plan, error) { return w.plan, w.planErr }

func (w *world) Config(context.Context, apix.Call) (map[string]any, error) { return w.config, nil }

func (w *world) Count(context.Context, apix.Call, time.Time) (int64, error) { return w.used, w.usedErr }

func (w *world) Reserve(_ context.Context, _ apix.Call, callSID string, _ int64, _ time.Time) (bool, error) {
	w.note("reserve " + callSID)
	return w.reserved, w.reserveErr
}

func (w *world) Holds(context.Context, apix.Call, string) (bool, error) { return w.holds, nil }

func (w *world) Begin(_ context.Context, _ apix.Call, number, _ string, _ time.Time) (phonecalls.Beginning, error) {
	w.note("begin " + number)
	return w.begun, w.beginErr
}

func (w *world) Placed(context.Context, apix.Call, string, string, phonecalls.Validation) error {
	w.note("placed")
	return w.placedErr
}

func (w *world) Withdraw(context.Context, apix.Call, string, string) error {
	w.note("withdraw")
	return nil
}

func (w *world) Standing(_ context.Context, _ apix.Call, number string, _ time.Time) (phonecalls.Standing, error) {
	w.note("standing " + number)
	return w.standing, nil
}

func (w *world) Drop(context.Context, apix.Call, string, time.Time) error {
	w.note("drop")
	return nil
}

func (w *world) List(context.Context, apix.Call) ([]phonecalls.Number, error) {
	return w.numbers, w.numbersErr
}

func (w *world) Primary(context.Context, apix.Call) (string, bool, error) {
	return w.primary, w.hasPrimary, w.primaryErr
}

func (w *world) Get(context.Context, apix.Call, string) (phonecalls.Record, error) {
	return w.record, w.recordErr
}

func (w *world) Delete(_ context.Context, _ apix.Call, id string) error {
	w.note("delete record " + id)
	return nil
}

func (w *world) Save(_ context.Context, _ apix.Call, number string, _ phonecalls.CallerID, _ time.Time) (string, error) {
	w.note("save " + number)
	return w.saveID, w.saveErr
}

func (w *world) StartValidation(_ context.Context, _ apix.Call, number string) (phonecalls.Validation, error) {
	w.note("twilio validate " + number)
	return w.validation, w.validationErr
}

func (w *world) CallerID(_ context.Context, _ apix.Call, number string) (phonecalls.CallerID, bool, error) {
	w.note("twilio lookup " + number)
	return w.callerID, w.verified, w.callerIDErr
}

func (w *world) DeleteCallerID(_ context.Context, _ apix.Call, sid string) error {
	w.note("twilio delete " + sid)
	return w.deleteErr
}

func (w *world) AccessToken(identity string, _ time.Time) (string, error) {
	return w.token + ":" + identity, w.tokenErr
}

func (w *world) ValidSignature(map[string]string, string) bool { return w.signatureOK }

func (w *world) ports() phonecalls.Ports {
	return phonecalls.Ports{Numbers: w, Claims: w, Provider: w, Usage: w, Entitlements: w, Overrides: w, Signer: w,
		Clock: clock.Fixed{T: at()}}
}

// served is one response as the shell would send it.
type served struct {
	status int
	body   string
	header map[string]string
}

type sink struct{ data []byte }

func (s *sink) Write(p []byte) (int, error) { s.data = append(s.data, p...); return len(p), nil }
func (s *sink) Flush() error                { return nil }

// request calls one of the unit's routes as the shell does: decode, handle, encode.
func (w *world) request(t *testing.T, method, pattern string, in apix.Input) (served, error) {
	t.Helper()
	return requestAs(t, w, apitest.CallForTest(t, owner), method, pattern, in)
}

func requestAs(t *testing.T, w *world, call apix.Call, method, pattern string, in apix.Input) (served, error) {
	t.Helper()
	if in.Path == nil {
		in.Path = func(string) string { return "" }
	}
	if in.Header == nil {
		in.Header = func(string) string { return "" }
	}
	for _, route := range phonecalls.Unit(w.ports()).Routes {
		if route.Method != method || route.Pattern != pattern {
			continue
		}
		out, err := route.Handle(t.Context(), call, in)
		if out.Stream != nil {
			var written sink
			if streamErr := out.Stream(t.Context(), &written); streamErr != nil {
				t.Fatal(streamErr)
			}
			return served{status: out.Status, body: string(written.data), header: out.Header}, err
		}
		raw, marshalErr := json.Marshal(out.Body)
		if marshalErr != nil {
			t.Fatal(marshalErr)
		}
		return served{status: out.Status, body: string(raw), header: out.Header}, err
	}
	t.Fatalf("no route %s %s", method, pattern)
	return served{}, nil
}

func body(text string) apix.Input { return apix.Input{Body: []byte(text)} }

func numberBody() apix.Input { return body(`{"phone_number":" ` + phone + ` "}`) }

// refusalOf returns the refusal an error carries, with its detail as JSON text.
func refusalOf(t *testing.T, err error) (*apix.Error, string) {
	t.Helper()
	var refusal *apix.Error
	if !errors.As(err, &refusal) {
		t.Fatalf("want a refusal, got %v", err)
	}
	detail, marshalErr := json.Marshal(refusal.Detail)
	if marshalErr != nil {
		t.Fatal(marshalErr)
	}
	return refusal, string(detail)
}

func wantRefusal(t *testing.T, name string, err error, status int, reason apix.Reason, detail string) {
	t.Helper()
	refusal, got := refusalOf(t, err)
	if refusal.Status != status || refusal.Reason != reason || got != detail {
		t.Errorf("%s: refusal = %d %s %s, want %d %s %s", name, refusal.Status, refusal.Reason, got, status, reason, detail)
	}
}
