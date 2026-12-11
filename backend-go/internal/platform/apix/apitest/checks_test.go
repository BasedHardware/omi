package apitest

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// D6. ScanLogs is the check a unit runs over its captured logs: a fixture uid, a seeded
// body or a key in any line fails the test, and the failure does not repeat the string.
func TestScanLogsFailsOnAFixtureUID(t *testing.T) {
	t.Parallel()
	clean := []byte(`{"msg":"request","unit":"things","tenant":"0123456789abcdef"}` + "\n")
	leaky := []byte(string(clean) + `{"msg":"saved thing for uid-test-1"}` + "\n")

	ok := &recorder{TB: t}
	ScanLogs(ok, clean, "uid-test-1", "private words")
	if len(ok.errors) != 0 {
		t.Fatalf("clean logs were reported: %v", ok.errors)
	}
	failed := &recorder{TB: t}
	ScanLogs(failed, leaky, "private words", "uid-test-1")
	if len(failed.errors) != 1 || !strings.Contains(failed.errors[0], "line 2") {
		t.Fatalf("a uid in line 2 was reported as %v", failed.errors)
	}
	if strings.Contains(failed.errors[0], "uid-test-1") {
		t.Fatal("the failure message repeats the leaked string: the message is itself a log")
	}
	empty := &recorder{TB: t}
	ScanLogs(empty, clean, "")
	if len(empty.errors) == 0 {
		t.Fatal("an empty forbidden string matched nothing and passed: it is a mistake in the test")
	}
}

// The kit watches for the uids it authenticated: a handler that logs one through the
// shell's logger cannot pass a parity run.
func TestKitRefusesToServeAfterAUIDReachesTheLog(t *testing.T) {
	t.Parallel()
	unit := manifestUnit(nil)
	kit, err := Mount(unit, Deps{Gate: OpenGate{}, Limiter: Unlimited{}})
	if err != nil {
		t.Fatal(err)
	}
	send := func(uid string) *httptest.ResponseRecorder {
		r := httptest.NewRequestWithContext(t.Context(), "POST", "/v1/conversations/with-tasks/page", strings.NewReader("{}"))
		r.Header.Set("Authorization", Bearer(uid))
		w := httptest.NewRecorder()
		kit.Handler().ServeHTTP(w, r)
		return w
	}
	if got := send("uid-test-1"); got.Code != http.StatusOK || kit.LeakedUID() {
		t.Fatalf("a clean request answered %d, leaked=%v", got.Code, kit.LeakedUID())
	}
	ScanLogs(t, kit.Logs(), "uid-test-1", TestAdminKey)
	if !strings.Contains(string(kit.Logs()), `"msg":"request"`) {
		t.Fatalf("the kit captured no request line: %s", kit.Logs())
	}
	// Something writes the uid to the shell's log.
	if _, err := kit.watch.Write([]byte(`{"msg":"debug","uid":"uid-test-1"}` + "\n")); err != nil {
		t.Fatal(err)
	}
	if !kit.LeakedUID() {
		t.Fatal("a uid in a log line was not noticed")
	}
	if got := send("uid-test-1"); got.Code != http.StatusInternalServerError {
		t.Fatalf("the kit kept serving after a leak (%d)", got.Code)
	}
}

func TestKitMountsWithTestAuthenticatorsAndRefusesWithoutAGateOrLimiter(t *testing.T) {
	t.Parallel()
	if _, err := Mount(manifestUnit(nil), Deps{Limiter: Unlimited{}}); err == nil {
		t.Error("the kit mounted a unit with no gate")
	}
	if _, err := Mount(manifestUnit(nil), Deps{Gate: OpenGate{}}); err == nil {
		t.Error("the kit mounted a unit with no limiter")
	}
	// A unit that does not mount yields a handler that fails every request, loudly.
	broken := manifestUnit(func(r *apix.Route) { r.Policy = apix.Policy{} })
	w := httptest.NewRecorder()
	Handler(broken, Deps{Gate: OpenGate{}, Limiter: Unlimited{}}).ServeHTTP(w,
		httptest.NewRequestWithContext(t.Context(), "POST", "/v1/conversations/with-tasks/page", nil))
	if w.Code != http.StatusInternalServerError || !strings.Contains(w.Body.String(), "apitest:") {
		t.Fatalf("a unit that does not mount answered %d %q", w.Code, w.Body)
	}
	// The kit.s service identity authenticates; another token is Python.s 403.
	service := manifestUnit(func(r *apix.Route) {
		r.Policy.Auth, r.Policy.Deletion, r.Policy.RateLimit = []apix.AuthClass{apix.AuthInternalOIDC}, apix.GateNone, apix.NoRateLimit()
		r.Handle = func(_ context.Context, call apix.Call, _ apix.Input) (apix.Output, error) {
			if call.Tenant() != "" {
				return apix.Output{}, errors.New("a service call has a tenant")
			}
			return apix.Output{Body: call.Principal().Class.String()}, nil
		}
	})
	kit := Open(t, service, Deps{Gate: OpenGate{}, Limiter: Unlimited{}})
	for token, want := range map[string]int{TestOIDCIdentity: http.StatusOK, "another-token": http.StatusForbidden} {
		r := httptest.NewRequestWithContext(t.Context(), "POST", "/v1/conversations/with-tasks/page", nil)
		r.Header.Set("Authorization", "Bearer "+token)
		w := httptest.NewRecorder()
		kit.Handler().ServeHTTP(w, r)
		if w.Code != want {
			t.Errorf("token %q answered %d, want %d (%s)", token, w.Code, want, w.Body)
		}
	}
	call := CallForTest(t, "uid-test-1")
	if call.Tenant() != "uid-test-1" || call.Err() != nil || len(call.Operation("step")) != 32 {
		t.Fatalf("CallForTest: tenant %q err %v", call.Tenant(), call.Err())
	}
}

type fixtureFence struct{}

func (fixtureFence) Name() string { return "fixture" }

func (fixtureFence) For(string, string, apix.Policy) (apix.Admit, error) {
	return func(_ context.Context, p apix.Principal, _ apix.Input) (apix.Principal, *apix.Error) {
		p.Keys = []string{"openai"}
		return p, nil
	}, nil
}

func TestKitValidatedKeys(t *testing.T) {
	t.Parallel()
	if got := CallForTest(t, "uid-test-1", "openai", "openrouter").Principal().Keys; !slices.Equal(got, []string{"openai", "openrouter"}) {
		t.Fatalf("CallForTest keys = %q", got)
	}

	unit := manifestUnit(func(r *apix.Route) {
		r.Handle = func(_ context.Context, call apix.Call, _ apix.Input) (apix.Output, error) {
			return apix.Output{Body: call.Principal().Keys}, nil
		}
	})
	kit := Open(t, unit, Deps{Gate: OpenGate{}, Limiter: Unlimited{}, Fences: []apix.Fence{fixtureFence{}}})
	r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, unit.Routes[0].Pattern, nil)
	r.Header.Set("Authorization", Bearer("uid-test-1"))
	w := httptest.NewRecorder()
	kit.Handler().ServeHTTP(w, r)
	if w.Code != http.StatusOK || w.Body.String() != `["openai"]` {
		t.Fatalf("mounted handler answered %d %s", w.Code, w.Body)
	}
}

func TestCheckSeriesAppliesMountsArithmetic(t *testing.T) {
	t.Parallel()
	unit := manifestUnit(nil)
	within, over := &recorder{TB: t}, &recorder{TB: t}
	CheckSeries(within, unit, unit.Series())
	CheckSeries(over, unit, unit.Series()-1)
	if len(within.errors) != 0 || len(over.errors) != 1 {
		t.Fatalf("at the budget: %v; one under: %v", within.errors, over.errors)
	}
	// The same number refuses the unit at Mount.
	if _, err := Mount(unit, Deps{Gate: OpenGate{}, Limiter: Unlimited{}, MaxSeries: unit.Series() - 1}); err == nil {
		t.Fatal("Mount accepted a unit over the series budget CheckSeries reports")
	}
}

// CheckDepartures holds a DESIGN note to its word: every departure id is asserted by a
// parity case that names it or by a Go test, named in its row, that exists.
func TestCheckDeparturesNeedsACaseOrAnExistingTestForEveryID(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	write := func(name, content string) string {
		path := filepath.Join(dir, name)
		if err := os.MkdirAll(filepath.Dir(path), 0o750); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, []byte(content), 0o600); err != nil {
			t.Fatal(err)
		}
		return path
	}
	design := write("DESIGN.md", strings.Join([]string{
		"# Unit", "", "## Departures from Python", "",
		"| ID | Python | Go | Test |", "| --- | --- | --- | --- |",
		"| D3 closed reasons | free text | closed | `TestD3Exists` |",
		"| A1 by a case | x | y | parity |",
		"| A2 names a test that is not there | x | y | `TestA2Missing` |",
		"| A3 names nothing | x | y | |",
		"", "## Another section", "", "| Z9 not a departure | | | |", "",
	}, "\n"))
	write("tests/unit_test.go", "package unit\n\nimport \"testing\"\n\nfunc TestD3Exists(t *testing.T) {}\n")
	write("corpus/case-1.json", `{"rules": ["A1"], "given": {}, "when": {}, "then": null}`)

	problems, err := departureProblems(Departures{Design: design, Corpus: filepath.Join(dir, "corpus"), Tests: filepath.Join(dir, "tests")})
	if err != nil {
		t.Fatal(err)
	}
	if len(problems) != 2 || !strings.Contains(problems[0], "A2") || !strings.Contains(problems[1], "A3") {
		t.Fatalf("problems = %v, want exactly A2 and A3", problems)
	}
	reported := &recorder{TB: t}
	CheckDepartures(reported, Departures{Design: design, Tests: filepath.Join(dir, "tests")})
	if len(reported.errors) != 3 {
		t.Fatalf("without the corpus A1 is unasserted too: %v", reported.errors)
	}
	empty := write("EMPTY.md", "# Unit\n\nNo table.\n")
	if problems, err := departureProblems(Departures{Design: empty}); err != nil || len(problems) != 1 {
		t.Fatalf("a DESIGN note with no departure rows: %v (%v)", problems, err)
	}
}

// The shell's own DESIGN note is held to the same rule: every departure it lists (D3, D4,
// D6, D9, D10 and A1 onwards) names a test that exists in apix, apitest or an adapter.
func TestApixDESIGNDeparturesAreAllAsserted(t *testing.T) {
	t.Parallel()
	root, err := repoRoot()
	if err != nil {
		t.Fatal(err)
	}
	design := filepath.Join(root, "backend-go", "docs", "ports", "apix", "DESIGN.md")
	all := t.TempDir()
	for _, dir := range []string{"internal/platform/apix", "internal/platform/apix/apitest", "internal/platform/apix/rules", "internal/adapters/apigate", "internal/adapters/apiratelimit"} {
		files, err := filepath.Glob(filepath.Join(root, "backend-go", dir, "*_test.go"))
		if err != nil || len(files) == 0 {
			t.Fatalf("no tests in %s (%v)", dir, err)
		}
		for _, file := range files {
			data, err := os.ReadFile(file)
			if err != nil {
				t.Fatal(err)
			}
			name := strings.ReplaceAll(dir, "/", "_") + "_" + filepath.Base(file)
			if err := os.WriteFile(filepath.Join(all, name), data, 0o600); err != nil {
				t.Fatal(err)
			}
		}
	}
	CheckDepartures(t, Departures{Design: design, Tests: all})
	rows := departureRows(readFile(t, design))
	ids := map[string]bool{}
	for _, row := range rows {
		ids[row.id] = true
	}
	for _, shared := range []string{"D3", "D4", "D6", "D9", "D10"} {
		if !ids[shared] {
			t.Errorf("the DESIGN note lost shared departure %s", shared)
		}
	}
}

func readFile(t *testing.T, path string) string {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	return string(data)
}
