package apix_test

import (
	"context"
	"errors"
	"go/parser"
	"go/token"
	"net/http"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// D6. Python's handlers and dependencies log uids as they go (for example
// backend/utils/other/endpoints.py:187). The shell writes one line per request whose keys
// are fixed and whose only tenant field is a salted hash: the uid, the path, the query, the
// body, header values, error text and panic values cannot reach it.
func TestD6LogLineCarriesNoUID(t *testing.T) {
	t.Parallel()
	fault := func(context.Context, apix.Call, apix.Input) (apix.Output, error) {
		return apix.Output{}, errors.New("users/uid-test-1 write failed: private words")
	}
	refusal := failing(&apix.Error{Status: 404, Reason: reasonNotFound, Detail: "no thing for uid-test-1"})
	b := newBench(t, unitOf(
		route("POST", "/v1/things/{id}", userPolicy(), echo),
		route("PUT", "/v1/things/{id}", userPolicy(), fault),
		route("DELETE", "/v1/things/{id}", userPolicy(), refusal),
		route("PATCH", "/v1/things/{id}", userPolicy(), func(context.Context, apix.Call, apix.Input) (apix.Output, error) {
			panic("uid-test-1 private words")
		}),
	))
	secret := map[string]string{"X-Other": "private words", "Cookie": "session=private words"}
	for _, method := range []string{"POST", "PUT", "DELETE", "PATCH", "GET"} {
		b.do(t, request{
			method: method, path: "/v1/things/uid-test-1?owner=uid-test-1&q=private+words", uid: testUID,
			body: `{"owner":"uid-test-1","text":"private words"}`, headers: secret,
		})
	}
	b.do(t, request{method: "GET", path: "/v1/users/uid-test-1/private"})                                                    // no route
	b.do(t, request{method: "POST", path: "/v1/things/7", uid: "uid-test-2"})                                                // another tenant
	b.do(t, request{method: "POST", path: "/v1/things/7", headers: map[string]string{"Authorization": "Bearer uid-test-1"}}) // refused
	b.gate.set("uid-test-3", apix.Marker{Exists: true, Status: "in_progress"})
	b.do(t, request{method: "POST", path: "/v1/things/7", uid: "uid-test-3"}) // gated

	logs := b.logs.String()
	for _, forbidden := range []string{testUID, "uid-test-2", "uid-test-3", "private", testAdminKey, "owner=", "session="} {
		if strings.Contains(logs, forbidden) {
			t.Errorf("the log contains %q", forbidden)
		}
	}
	allowed := map[string]bool{
		"time": true, "level": true, "msg": true, "request_id": true, "unit": true, "route": true, "method": true,
		"status": true, "reason": true, "duration_ms": true, "tenant": true, "auth": true, "undeclared_reason": true, "stack": true,
	}
	lines := b.logs.lines(t)
	if len(lines) != 9 {
		t.Fatalf("%d request lines for 9 requests", len(lines))
	}
	hash := regexp.MustCompile(`^[0-9a-f]{16}$`)
	tenants := map[string]int{}
	for _, line := range lines {
		for key := range line {
			if !allowed[key] {
				t.Errorf("the request line has a key outside the fixed set: %q", key)
			}
		}
		if tenant, has := line["tenant"].(string); has {
			if !hash.MatchString(tenant) {
				t.Errorf("tenant field %q is not a 16-hex hash", tenant)
			}
			tenants[tenant]++
		}
	}
	// One tenant's lines share one hash, so they can be followed; three tenants, three hashes.
	if len(tenants) != 3 {
		t.Fatalf("tenant hashes: %v", tenants)
	}
	// The hash is keyed: another salt gives another hash for the same uid.
	other := newBench(t, unitOf(route("POST", "/v1/things/{id}", userPolicy(), echo)),
		withConfig(func(c *apix.Config) { c.LogSalt = []byte("another-salt-0123456789") }))
	other.do(t, request{method: "POST", path: "/v1/things/7", uid: "uid-test-2"})
	if salted, isText := other.logs.lines(t)[0]["tenant"].(string); !isText || tenants[salted] != 0 || !hash.MatchString(salted) {
		t.Fatalf("the tenant hash does not depend on the salt (%q)", salted)
	}
}

// QuietSuccess drops the line for a request that ended below 400. Refusals, faults and
// panics still log, and the counter still observes the successful request.
func TestQuietSuccessLogsOnlyFailures(t *testing.T) {
	t.Parallel()
	fault := func(context.Context, apix.Call, apix.Input) (apix.Output, error) {
		return apix.Output{}, errors.New("write failed")
	}
	b := newBench(t, unitOf(
		route("POST", "/v1/things/{id}", userPolicy(), echo),
		route("PUT", "/v1/things/{id}", userPolicy(), fault),
		route("DELETE", "/v1/things/{id}", userPolicy(), failing(&apix.Error{Status: 404, Reason: reasonNotFound})),
		route("PATCH", "/v1/things/{id}", userPolicy(), func(context.Context, apix.Call, apix.Input) (apix.Output, error) {
			panic("boom")
		}),
	), withConfig(func(c *apix.Config) { c.QuietSuccess = true }))
	for _, method := range []string{"POST", "PUT", "DELETE", "PATCH"} {
		b.do(t, request{method: method, path: "/v1/things/7", uid: testUID})
	}
	var statuses []float64
	for _, line := range b.logs.lines(t) {
		status, ok := line["status"].(float64)
		if !ok {
			t.Fatalf("logged line has no numeric status: %v", line)
		}
		statuses = append(statuses, status)
	}
	if len(statuses) != 3 || statuses[0] != 500 || statuses[1] != 404 || statuses[2] != 500 {
		t.Fatalf("logged statuses %v, want the fault, the refusal and the panic", statuses)
	}
	if n := b.requests(t, "things", "/v1/things/{id}", "POST", "2xx", apix.ReasonAdminImpersonation); n != 1 {
		t.Fatalf("the quiet success was not counted: %v", n)
	}
}

// A stream that fails after its 200 went out is still a failure: QuietSuccess logs it.
func TestQuietSuccessLogsAStreamThatFailsAfterItsStatus(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name string
		err  error
		want int
	}{{"a clean stream", nil, 0}, {"a failed stream", errors.New("upstream reset"), 1}} {
		b := newBench(t, unitOf(route("GET", "/v1/things/stream", streamPolicy(), streaming(
			func(_ context.Context, _ apix.Call, w apix.StreamWriter) error {
				if _, err := w.Write([]byte("data: 1\n\n")); err != nil {
					return err
				}
				return tc.err
			}))), withConfig(func(c *apix.Config) { c.QuietSuccess = true }))
		if got := b.do(t, request{method: "GET", path: "/v1/things/stream", uid: testUID}); got.Code != http.StatusOK {
			t.Fatalf("%s: got %d", tc.name, got.Code)
		}
		if lines := b.logs.lines(t); len(lines) != tc.want {
			t.Errorf("%s: %d request lines, want %d", tc.name, len(lines), tc.want)
		}
	}
}

// D10. Python reads the environment at import and per call (ADMIN_KEY at
// backend/utils/other/endpoints.py:170, HTTP_*_TIMEOUT at backend/main.py:169-199,
// RATE_LIMIT_BOOST and RATE_LIMIT_SHADOW_MODE at backend/utils/rate_limit_config.py). The
// shell takes typed values from the binary and reads none of these variables.
func TestD10ShellReadsNoEnvironment(t *testing.T) {
	// Not parallel: it sets the variables Python would read.
	for name, value := range map[string]string{
		"ADMIN_KEY": "env-admin-key-0123456789abcdef", "ADMIN_KEY_AUTH_ENABLED": "false",
		"HTTP_DEFAULT_TIMEOUT": "0.000001", "HTTP_POST_TIMEOUT": "0.000001", "HTTP_MAXIMUM_AGE_SECONDS": "0",
		"RATE_LIMIT_SHADOW_MODE": "true", "RATE_LIMIT_BOOST": "1000", "ACCOUNT_DELETION_MARKER_CACHE_ENABLED": "true",
	} {
		t.Setenv(name, value)
	}
	policy := limitedPolicy(apix.OutageRefuse)
	policy.RateLimit.Max = 1
	b := newBench(t, unitOf(route("POST", "/v1/things/{id}", policy, echo)))
	stamp := map[string]string{"X-Request-Start-Time": strconv.FormatInt(time.Now().Unix()-30, 10)}
	if got := b.do(t, request{method: "POST", path: "/v1/things/7", uid: testUID, headers: stamp}); got.Code != http.StatusOK {
		t.Fatalf("the configured admin key, timeout or skew allowance was overridden by the environment: %d %s", got.Code, got.Body)
	}
	if got := b.do(t, request{method: "POST", path: "/v1/things/7", uid: testUID}); got.Code != http.StatusTooManyRequests {
		t.Fatalf("the environment's boost or shadow mode reached the limiter: %d", got.Code)
	}
	withEnvKey := request{method: "POST", path: "/v1/things/7", headers: map[string]string{"Authorization": "Bearer env-admin-key-0123456789abcdef" + testUID}}
	if got := b.do(t, withEnvKey); got.Code != http.StatusUnauthorized {
		t.Fatalf("the environment's admin key authenticated: %d", got.Code)
	}

	// Check production imports in both the shell and its rules.
	for _, dir := range []string{".", "rules"} {
		files, err := filepath.Glob(filepath.Join(dir, "*.go"))
		if err != nil || len(files) == 0 {
			t.Fatalf("no Go files in %s (%v)", dir, err)
		}
		for _, file := range files {
			if strings.HasSuffix(file, "_test.go") {
				continue
			}
			parsed, err := parser.ParseFile(token.NewFileSet(), file, nil, parser.ImportsOnly)
			if err != nil {
				t.Fatal(err)
			}
			for _, imported := range parsed.Imports {
				if path := strings.Trim(imported.Path.Value, `"`); path == "os" || path == "syscall" {
					t.Errorf("%s imports %s: the shell reads no environment", file, path)
				}
			}
		}
	}
}
