// Package apitest is the test kit for a unit built on apix: a Call for a port's own tests,
// the unit mounted on a real apix.Server with test authenticators, and the checks every
// unit runs (policy against the manifest, logs, series budget, departures).
package apitest

import (
	"io"
	"net/http"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// TestAdminKey is the admin key the kit's authenticators accept when Deps.AdminKey is
// empty. A request authenticates as a user with "Authorization: Bearer <key><uid>", the
// form the Python app accepts (backend/utils/other/endpoints.py:170-188), so one parity
// case drives both runtimes.
const TestAdminKey = "apitest-admin-key-0123456789abcdef"

// Deps is what a unit under test is mounted with.
type Deps struct {
	// Gate and Limiter are required. OpenGate and Unlimited are the explicit stand-ins for
	// a unit that touches neither Firestore nor Redis.
	Gate    apix.Gate
	Limiter apix.Limiter
	// Auth adds or replaces authenticators, for a unit with its own mechanism (Developer
	// API keys, MCP, support).
	Auth apix.Authenticators
	// AdminKey replaces TestAdminKey.
	AdminKey string
	// Clock is the shell's clock; nil means the wall clock.
	Clock clock.Clock
	// Log receives the shell's JSON log lines; nil discards them.
	Log io.Writer
	// Timeouts replaces apix.DefaultTimeouts.
	Timeouts map[apix.TimeoutClass]time.Duration
}

// CallForTest returns a live Call for tenant, for an adapter's or a family's own tests.
func CallForTest(tb testing.TB, tenant string) apix.Call {
	tb.Helper()
	return apix.CallForTest(tb, apix.TestCall{
		Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: tenant},
		Unit:      "apitest", Method: http.MethodPost, Pattern: "/apitest",
	})
}

// Handler mounts one unit on a real apix.Server with test authenticators and returns the
// API handler. It is what a unit's cmd/parityd/unit_<id>.go and its package tests serve.
// A unit that does not mount yields a handler that answers every request with 500 and the
// refusal, so a run cannot pass by serving nothing.
func Handler(unit apix.Unit, deps Deps) http.Handler {
	return refused("apitest: Handler is not built yet (unit " + unit.Name + ")")
}

func refused(message string) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		http.Error(w, message, http.StatusInternalServerError)
	})
}

// CheckPolicies compares each route's Policy with its entry in
// backend/route_policy_manifest.yaml and fails on a difference. A route with no entry is
// reported with t.Log as "policy first stated in Go".
func CheckPolicies(tb testing.TB, unit apix.Unit) {
	tb.Helper()
	tb.Fatalf("apitest: CheckPolicies is not built yet (unit %s)", unit.Name)
}

// ScanLogs fails the test when the captured log output contains any forbidden string: a
// fixture uid, a seeded body, a key.
func ScanLogs(tb testing.TB, logs []byte, forbidden ...string) {
	tb.Helper()
	tb.Fatalf("apitest: ScanLogs is not built yet (%d bytes, %d strings)", len(logs), len(forbidden))
}

// CheckSeries fails the test when the unit's request-metric series exceed budget.
func CheckSeries(tb testing.TB, unit apix.Unit, budget int) {
	tb.Helper()
	tb.Fatalf("apitest: CheckSeries is not built yet (unit %s, budget %d)", unit.Name, budget)
}

// Departures names where a unit's departures are declared and where they are asserted.
type Departures struct {
	// Design is the path of the unit's DESIGN.md.
	Design string
	// Corpus is the directory of the unit's parity cases.
	Corpus string
	// Tests is a directory of Go tests; a departure whose DESIGN row names a test that
	// exists there is asserted by it. Empty means only parity cases count.
	Tests string
}

// CheckDepartures fails the test when a departure id named in the DESIGN note's Departures
// section is asserted by no parity case (in its "rules") and no named Go test.
func CheckDepartures(tb testing.TB, where Departures) {
	tb.Helper()
	tb.Fatalf("apitest: CheckDepartures is not built yet (%s)", where.Design)
}
