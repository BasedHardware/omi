package apigate_test

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// recorded is the gate section of apix/testdata/python_vectors.json: what Python's
// enforce_account_deletion_http_access returned for each marker.
type recorded struct {
	Gate struct {
		Markers []struct {
			Marker struct {
				Exists bool `json:"exists"`
				Raw    any  `json:"raw"`
			} `json:"marker"`
			Python struct {
				Status int `json:"status"`
				Detail any `json:"detail"`
			} `json:"python"`
		} `json:"markers"`
	} `json:"gate"`
}

func loadRecorded(t *testing.T) recorded {
	t.Helper()
	data, err := os.ReadFile("../../platform/apix/testdata/python_vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var v recorded
	if err := json.Unmarshal(data, &v); err != nil || len(v.Gate.Markers) == 0 {
		t.Fatalf("python_vectors.json has no gate markers (%v)", err)
	}
	return v
}

func open(t *testing.T) (docstoretest.Bench, *apigate.Gate) {
	t.Helper()
	bench := docstoretest.Open(t)
	gate, err := apigate.New(bench.Store, 5*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	return bench, gate
}

// Reproduces _s4_read_deletion_status, backend/database/account_deletion_marker.py:96-111,
// on the Firestore emulator: the gate reads wipe_status from account_deletions/{uid}, and
// for every marker Python was recorded with, the shell's decision over what the adapter
// read is Python's, and agrees with the fence docstore applies to writes.
func TestStatusAndDecisionMatchPythonForEveryRecordedMarker(t *testing.T) {
	t.Parallel()
	bench, gate := open(t)
	for i, tc := range loadRecorded(t).Gate.Markers {
		uid := fmt.Sprintf("uid-test-marker-%d", i)
		if tc.Marker.Exists {
			fields := map[string]any{"uid": uid}
			if tc.Marker.Raw != nil {
				fields["wipe_status"] = tc.Marker.Raw
			}
			bench.Mark(t, uid, fields)
		}
		marker, err := gate.Status(t.Context(), uid)
		if err != nil {
			t.Fatalf("marker %d: %v", i, err)
		}
		if marker.Exists != tc.Marker.Exists {
			t.Errorf("marker %d: Exists = %v, want %v", i, marker.Exists, tc.Marker.Exists)
		}
		decision := rules.Gate(marker.Exists, marker.Status)
		if python := tc.Python.Status != 0; decision.Blocked != python {
			t.Errorf("marker %d (%#v): Go blocks=%v, Python blocks=%v", i, tc.Marker.Raw, decision.Blocked, python)
		}
		if fence := docstore.Blocks(marker.Exists, marker.Status); decision.Blocked != fence {
			t.Errorf("marker %d (%#v): the gate says blocked=%v and the write fence says %v", i, tc.Marker.Raw, decision.Blocked, fence)
		}
	}
}

func TestStatusOfAMarkerWithNoFieldsExistsAndBlocks(t *testing.T) {
	t.Parallel()
	bench, gate := open(t)
	bench.Mark(t, "uid-test-empty", map[string]any{})
	marker, err := gate.Status(t.Context(), "uid-test-empty")
	if err != nil {
		t.Fatal(err)
	}
	if !marker.Exists || marker.Status != nil || !rules.Gate(marker.Exists, marker.Status).Blocked {
		t.Fatalf("an empty marker document read as %+v: it must exist and block", marker)
	}
	absent, err := gate.Status(t.Context(), "uid-test-absent")
	if err != nil || absent.Exists || rules.Gate(absent.Exists, absent.Status).Blocked {
		t.Fatalf("no marker read as %+v (%v)", absent, err)
	}
}

// An unreadable marker is an error, never "no marker" (_account_deletion_status,
// backend/utils/other/endpoints.py:103-118, answers 503 for it).
func TestStatusReturnsAnErrorWhenTheMarkerCannotBeRead(t *testing.T) {
	// Not parallel: the Firestore client library reads FIRESTORE_EMULATOR_HOST itself and
	// prefers it to the configured endpoint, so the variable must name the dead address
	// too. Parallel tests open their stores after this test has restored it.
	t.Setenv(docstoretest.HostEnv, "127.0.0.1:1")
	// A Firestore nothing listens on.
	store, err := docstore.Open(t.Context(), docstore.Config{Project: "demo-unreachable", Emulator: "127.0.0.1:1"})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := store.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	// The read is bounded by the gate's own timeout, not by the caller's context.
	gate, err := apigate.New(store, 300*time.Millisecond)
	if err != nil {
		t.Fatal(err)
	}
	if marker, statusErr := gate.Status(t.Context(), "uid-test-1"); statusErr == nil {
		t.Fatalf("an unreachable Firestore read as %+v with no error", marker)
	}
	if gate.Ready(t.Context()) == nil {
		t.Fatal("Ready reported an unreachable Firestore as ready")
	}

	// Through the shell that is the retryable 503, well inside the route's deadline, and
	// the handler does not run.
	ran := false
	kit := apitest.Open(t, thingsUnit(func(context.Context, apix.Call, apix.Input) (apix.Output, error) {
		ran = true
		return apix.Output{}, nil
	}), apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}, Timeouts: shortTimeouts()})
	got := call(t, kit, "uid-test-1")
	want := `{"detail":{"code":"account_deletion_state_unavailable","retryable":true}}`
	if got.Code != http.StatusServiceUnavailable || got.Body.String() != want || ran {
		t.Fatalf("got %d %s ran=%v", got.Code, got.Body, ran)
	}
}

func TestReadyReadsTheMarkerCollection(t *testing.T) {
	t.Parallel()
	bench, gate := open(t)
	if err := gate.Ready(t.Context()); err != nil {
		t.Fatalf("Ready on a reachable Firestore: %v", err)
	}
	if _, err := apigate.New(nil, time.Second); err == nil {
		t.Fatal("New accepted a nil store")
	}
	if _, err := apigate.New(bench.Store, 0); err == nil {
		t.Fatal("New accepted no read timeout: an unreachable Firestore would hold a request for its whole deadline")
	}
}

// The crash-and-race row of docs/ports/apix/DESIGN.md: the gate read finds no marker, the
// deletion starts, and then the handler writes. The write goes through docstore.Fenced,
// which reads the marker in its own transaction and refuses; the shell answers the gate's
// response for the marker as it now reads; nothing is written.
func TestGateReadThenDeletionStartsFencedWriteIsRefused(t *testing.T) {
	t.Parallel()
	bench, gate := open(t)
	ref, err := docstore.Doc("users", "uid-test-race", "things", "thing-1")
	if err != nil {
		t.Fatal(err)
	}
	startDeletion := true
	handler := func(ctx context.Context, call apix.Call, _ apix.Input) (apix.Output, error) {
		if startDeletion {
			// The gate has already let this request through.
			bench.Mark(t, call.Tenant(), map[string]any{"wipe_status": "in_progress"})
		}
		writeErr := bench.Store.Fenced(ctx, call, call.Tenant(), func(tx *docstore.Tx) error {
			return tx.Create(ref, map[string]any{"name": "synthetic"})
		})
		if writeErr != nil {
			return apix.Output{}, fmt.Errorf("create thing: %w", writeErr)
		}
		return apix.Output{Status: http.StatusCreated}, nil
	}
	kit := apitest.Open(t, thingsUnit(handler), apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}})

	got := call(t, kit, "uid-test-race")
	want := `{"detail":{"code":"account_deletion_in_progress","retryable":false,"status":"in_progress"}}`
	if got.Code != http.StatusForbidden || !sameJSON(t, got.Body.String(), want) {
		t.Fatalf("got %d %s", got.Code, got.Body)
	}
	if bench.Exists(t, "users/uid-test-race/things/thing-1") {
		t.Fatal("the write landed for an account whose deletion had started")
	}

	// The control: with no deletion the same handler writes, so the refusal above is the fence.
	startDeletion = false
	other, err := docstore.Doc("users", "uid-test-live", "things", "thing-1")
	if err != nil {
		t.Fatal(err)
	}
	ref = other
	if got := call(t, kit, "uid-test-live"); got.Code != http.StatusCreated {
		t.Fatalf("the control request answered %d %s", got.Code, got.Body)
	}
	if !bench.Exists(t, "users/uid-test-live/things/thing-1") {
		t.Fatal("the control write did not land")
	}
	// And once the marker blocks, the gate refuses before the handler runs.
	bench.Mark(t, "uid-test-live", map[string]any{"wipe_status": "pending_deletion"})
	if got := call(t, kit, "uid-test-live"); got.Code != http.StatusForbidden || !strings.Contains(got.Body.String(), "account_pending_deletion") {
		t.Fatalf("a marked account answered %d %s", got.Code, got.Body)
	}
}

func thingsUnit(handler apix.HandlerFunc) apix.Unit {
	return apix.Unit{
		Name: "things",
		Routes: []apix.Route{{
			Method: "POST", Pattern: "/v1/things", Handle: handler,
			Policy: apix.Policy{
				Auth: []apix.AuthClass{apix.AuthFirebaseUser}, Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(),
				Timeout: apix.TimeoutDefault, MaxBodyBytes: 1 << 10,
				Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainConversations,
			},
		}},
		Reasons: []apix.Reason{"thing_not_found"},
	}
}

func shortTimeouts() map[apix.TimeoutClass]time.Duration {
	timeouts := apix.DefaultTimeouts()
	for class := range timeouts {
		timeouts[class] = 2 * time.Second
	}
	return timeouts
}

func call(t *testing.T, kit *apitest.Kit, uid string) *httptest.ResponseRecorder {
	t.Helper()
	r := httptest.NewRequestWithContext(t.Context(), "POST", "/v1/things", strings.NewReader("{}"))
	r.Header.Set("Authorization", apitest.Bearer(uid))
	w := httptest.NewRecorder()
	kit.Handler().ServeHTTP(w, r)
	return w
}

func sameJSON(t *testing.T, got, want string) bool {
	t.Helper()
	var g, w any
	if err := json.Unmarshal([]byte(got), &g); err != nil {
		return false
	}
	if err := json.Unmarshal([]byte(want), &w); err != nil {
		t.Fatal(err)
	}
	gb, errG := json.Marshal(g)
	wb, errW := json.Marshal(w)
	return errG == nil && errW == nil && string(gb) == string(wb)
}
