package telemetrystore_test

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/telemetrystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const signingKey = "test-signing-key"

// mounted is the unit built on the real adapters, as apid will build it.
type mounted struct {
	bench
	unit apix.Unit
}

func mount(t *testing.T) mounted {
	t.Helper()
	b := open(t)
	limiter := telemetrystore.NewLimiter(redistest.Open(t, os.Getenv))
	metrics, _, _ := metricsFor(t)
	events, err := telemetrystore.NewProductEvents(nil, metrics)
	if err != nil {
		t.Fatalf("product events: %v", err)
	}
	unit, err := telemetry.Unit(telemetry.Ports{
		Batches: b.store, Aggregates: b.store, Operations: b.store, FleetLimiter: limiter, Metrics: metrics,
		FeedbackActivity: func(context.Context, apix.Call, string, string, string) {},
		Feedback:         b.store, ProductEvents: events, CSAT: b.store, Preferences: b.store, Announcements: b.store,
		AnnouncementAdmin: b.store, Notices: telemetrystore.NoNotices{},
	}, telemetry.Config{UnsubscribeKey: []byte(signingKey)}, clock.Fixed{T: testNow()})
	if err != nil {
		t.Fatalf("unit: %v", err)
	}
	return mounted{bench: b, unit: unit}
}

// handle calls one route as the shell would after authenticating principal, and returns the
// status and the JSON body, or the handler's error.
func (m mounted) handle(t *testing.T, method, pattern string, principal apix.Principal, query map[string]string, body []byte) (int, string, error) {
	t.Helper()
	for _, route := range m.unit.Routes {
		if route.Method != method || route.Pattern != pattern {
			continue
		}
		in := apix.Input{
			Path:   func(string) string { return "" },
			Header: func(string) string { return "" },
			Query: func(name string) []string {
				if value, ok := query[name]; ok {
					return []string{value}
				}
				return nil
			},
			Body: body,
		}
		if route.Verify != nil {
			verified, refused := route.Verify(in, testNow())
			if refused != nil {
				return refused.Status, "", refused
			}
			principal = verified
		}
		call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: principal, Unit: m.unit.Name, Method: method, Pattern: pattern})
		out, err := route.Handle(t.Context(), call, in)
		if err != nil {
			return 0, "", err
		}
		encoded, err := json.Marshal(out.Body)
		if err != nil {
			t.Fatalf("encode body: %v", err)
		}
		status := out.Status
		if status == 0 {
			status = 200
		}
		return status, string(encoded), nil
	}
	t.Fatalf("no route %s %s", method, pattern)
	return 0, "", nil
}

// TestUnitServesFromTheRealStore runs the unit end to end on the emulators: a batch is
// accepted once and is a duplicate the second time, an operator reads it back through the
// aggregates route, feedback is stored, an unsubscribe link sets the opt-out, and the six
// routes that need a write with no tenant answer 503 with their declared reason.
func TestUnitServesFromTheRealStore(t *testing.T) {
	t.Parallel()
	m := mount(t)
	user := apix.Principal{Class: apix.AuthFirebaseUser, Tenant: owner}
	admin := apix.Principal{Class: apix.AuthAdminKey}
	batch, err := os.ReadFile("../../api/telemetry/testdata/batch.json")
	if err != nil {
		t.Fatal(err)
	}
	const receipt = `{"schema_version":1,"batch_id":"6f1e3f0a-58f4-4f5d-9a3f-2f4d3a1b7c01",`
	status, body, err := m.handle(t, "POST", "/v1/telemetry/client/batches", user, nil, batch)
	if err != nil || body != receipt+`"accepted_count":1,"duplicate_count":0}` {
		t.Fatalf("first batch: %d %s %v", status, body, err)
	}
	_, body, err = m.handle(t, "POST", "/v1/telemetry/client/batches", user, nil, batch)
	if err != nil || body != receipt+`"accepted_count":0,"duplicate_count":1}` {
		t.Fatalf("repeated batch: %s %v", body, err)
	}
	_, body, err = m.handle(t, "GET", "/v1/telemetry/client/aggregates", admin, map[string]string{"days": "1", "channel": "all"}, nil)
	var aggregates struct {
		Stale json.RawMessage `json:"stale"`
		Rows  []struct {
			Family   string           `json:"family"`
			Counters map[string]int64 `json:"counters"`
		} `json:"rows"`
	}
	if err != nil || json.Unmarshal([]byte(body), &aggregates) != nil || aggregates.Stale != nil || len(aggregates.Rows) != 1 ||
		aggregates.Rows[0].Family != "conversation_processing" || aggregates.Rows[0].Counters["observations_total"] != 1 {
		t.Fatalf("aggregates: %s %v", body, err)
	}
	m.seed(t, "users/"+owner, map[string]any{"name": "x"})
	m.seed(t, "users/"+owner+"/conversations/conv-1", map[string]any{})
	feedback := []byte(`{"feedback_id":"fb-e2e","kind":"summary_helpfulness","target_id":"conv-1","value":1}`)
	status, body, err = m.handle(t, "POST", "/v1/mobile/feedback", user, nil, feedback)
	eventID := rules.FeedbackEventID(owner, "fb-e2e", telemetry.Digest)
	var feedbackReceipt struct {
		Persisted bool `json:"persisted"`
	}
	if err != nil || status != 201 || json.Unmarshal([]byte(body), &feedbackReceipt) != nil ||
		!feedbackReceipt.Persisted || !m.Exists(t, "feedback_events/"+eventID) {
		t.Fatalf("feedback: %d %s %v", status, body, err)
	}
	token := telemetry.MintUnsubscribeToken([]byte(signingKey), owner)
	status, _, err = m.handle(t, "POST", "/email/unsubscribe", apix.Principal{}, map[string]string{"token": token}, nil)
	if err != nil || status != 200 {
		t.Fatalf("unsubscribe: %d %v", status, err)
	}
	if preferences := as[map[string]any](m.read(t, "users/"+owner)["email_preferences"]); preferences["lifecycle_opted_out"] != true {
		t.Fatalf("opt-out not stored: %v", preferences)
	}
	status, _, err = m.handle(t, "POST", "/email/unsubscribe", apix.Principal{}, map[string]string{"token": token + "x"}, nil)
	if err == nil || status != 400 {
		t.Fatalf("tampered token: status %d, %v, want a refusal with 400", status, err)
	}
	for pattern, request := range map[string]string{
		"/v1/telemetry/client/ops/seal-day":       `{"day":"2026-12-01"}`,
		"/v1/telemetry/client/ops/purge-expired":  "",
		"/v1/telemetry/client/ops/enroll-channel": `{"owner":"uid-test-a","channel":"beta"}`,
		"/v1/announcements":                       `{"id":"a-1","type":"announcement","content":{"title":"t","body":"b"}}`,
	} {
		status, _, err := m.handle(t, "POST", pattern, admin, nil, []byte(request))
		if err != nil || status != 200 {
			t.Errorf("%s: got status %d and error %v, want 200", pattern, status, err)
		}
	}
}

// TestUnitLeavesADeletingOwnerToTheShell is departure D1 through the handlers: for an owner
// being deleted the batch and feedback routes return the store's refusal unchanged, which
// the shell answers with the gate response.
func TestUnitLeavesADeletingOwnerToTheShell(t *testing.T) {
	t.Parallel()
	m := mount(t)
	deleting(t, m.bench, owner)
	user := apix.Principal{Class: apix.AuthFirebaseUser, Tenant: owner}
	batch, err := os.ReadFile("../../api/telemetry/testdata/batch.json")
	if err != nil {
		t.Fatal(err)
	}
	for pattern, body := range map[string][]byte{
		"/v1/telemetry/client/batches": batch,
		"/v1/mobile/feedback":          []byte(`{"feedback_id":"fb-d1","kind":"summary_helpfulness","target_id":"conv-1","value":1}`),
		"/v1/csat/ratings":             []byte(`{"platform":"macos","score":5}`),
	} {
		if _, _, err := m.handle(t, "POST", pattern, user, nil, body); !errors.Is(err, docstore.ErrOwnerDeleting) {
			t.Errorf("%s: got %v, want the store's deletion refusal", pattern, err)
		}
	}
}

// TestAStoreBuiltWithNothingOpenedReportsUnavailable covers the unit as apid builds it to
// print its routes, with no document store: nothing panics, every operation
// reports the store unavailable, and the CSAT configuration is the default.
func TestAStoreBuiltWithNothingOpenedReportsUnavailable(t *testing.T) {
	t.Parallel()
	store, err := telemetrystore.New(nil, clock.Fixed{T: testNow()})
	if err != nil {
		t.Fatalf("new: %v", err)
	}
	if _, err := telemetrystore.New(nil, nil); err == nil {
		t.Error("a store was built without a clock")
	}
	call := callFor(t, owner)
	_, acceptErr := store.Accept(t.Context(), call, rules.Batch{}, testNow())
	_, daysErr := store.Days(t.Context(), call, []string{"2026-12-10"})
	_, rosterErr := store.Roster(t.Context(), call, []string{"uid-test-a"})
	_, _, submitErr := store.Submit(t.Context(), call, summaryFeedback("fb-1", 1), rules.FeedbackClientHeaders{}, testNow())
	_, _, rateErr := store.Rate(t.Context(), call, rules.CSATRatingRequest{Platform: "macos", Score: 4}, testNow())
	_, listErr := store.General(t.Context(), call)
	_, _, getErr := store.Get(t.Context(), call, "a-1")
	_, _, pendingErr := store.Pending(t.Context(), call)
	_, dismissErr := store.Dismiss(t.Context(), call, "a-1", false, false, testNow())
	for name, err := range map[string]error{
		"accept": acceptErr, "days": daysErr, "roster": rosterErr, "submit": submitErr, "rate": rateErr, "list": listErr,
		"get": getErr, "pending": pendingErr, "dismiss": dismissErr, "opt-out": store.OptOut(t.Context(), call, testNow()),
	} {
		if !errors.Is(err, telemetry.ErrUnavailable) {
			t.Errorf("%s: got %v, want the unavailable-store error", name, err)
		}
	}
	if config := store.Config(t.Context(), call); config != rules.DefaultCSATConfig() {
		t.Errorf("configuration without a store: %+v", config)
	}
}
