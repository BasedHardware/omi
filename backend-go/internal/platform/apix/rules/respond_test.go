package rules_test

import (
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

// Reproduces the stale-request refusal, backend/utils/other/timeout.py:105-123.
func TestClockSkewMatchesPythonForEveryRecordedHeader(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	for _, tc := range v.Timeout.Skew {
		header := ""
		if tc.Header != nil {
			header = *tc.Header
		}
		t.Run("header "+header, func(t *testing.T) {
			t.Parallel()
			response, refused := rules.ClockSkew(header, v.Timeout.Now, v.Timeout.Defaults.MaximumAge, v.Timeout.Defaults.Allowance)
			if refused != (tc.Status == 408) {
				t.Fatalf("refused = %v, Python status %d", refused, tc.Status)
			}
			if !refused {
				return
			}
			if response.Status != 408 || response.Reason != rules.ReasonClockSkew || !sameJSON(t, response.Body(), tc.Body) {
				t.Fatal("the 408 differs from Python's")
			}
		})
	}
}

// Reproduces backend/utils/other/timeout.py:158: 504 with no body.
func TestDeadlineExceededIsPythonsBare504(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	response := rules.DeadlineExceeded()
	if response.Status != v.Timeout.Deadline.Status || response.Body() != nil || v.Timeout.Deadline.Body != "" {
		t.Fatalf("got %+v, Python %+v", response, v.Timeout.Deadline)
	}
}

// Reproduces Starlette's 404 and 405 and the erased-account handler, backend/main.py:123-125.
func TestRoutingResponsesMatchFastAPI(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	notFound := rules.NoRoute()
	if want := v.FastAPI["no_route"]; notFound.Status != want.Status || !sameJSON(t, notFound.Body(), want.Body) {
		t.Fatal("404 differs")
	}
	notAllowed := rules.MethodNotAllowed([]string{"POST"})
	want := v.FastAPI["method_not_allowed"]
	if notAllowed.Status != want.Status || !sameJSON(t, notAllowed.Body(), want.Body) || notAllowed.Header["Allow"] != want.Allow {
		t.Fatalf("405 differs: %+v", notAllowed)
	}
	if got := rules.MethodNotAllowed([]string{"POST", "GET"}).Header["Allow"]; got != "GET, POST" {
		t.Fatalf("Allow = %q", got)
	}
	erased := rules.Erased()
	if erased.Status != 410 || !sameJSON(t, erased.Body(), map[string]any{"detail": "Account has been erased."}) {
		t.Fatalf("410 differs: %+v", erased)
	}
	internal := rules.Internal("unknown")
	if internal.Status != 500 || !sameJSON(t, internal.Body(), map[string]any{"detail": "Internal Server Error"}) {
		t.Fatalf("500 differs: %+v", internal)
	}
	if words, ok := v.FastAPI["unhandled"].Body.(string); !ok || words != "Internal Server Error" {
		t.Fatal("Python's unhandled-exception words changed")
	}
}

// Reproduces the header checks of get_current_user_uid, backend/utils/other/endpoints.py:346-351.
func TestBearerMatchesPythonForEveryRecordedHeader(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	for _, tc := range v.Bearer {
		header := ""
		if tc.Authorization != nil {
			header = *tc.Authorization
		}
		t.Run("authorization "+strings.ReplaceAll(header, v.AdminKey, "<key>"), func(t *testing.T) {
			t.Parallel()
			token, problem := rules.Bearer(header)
			var response rules.Response
			switch problem {
			case rules.BearerMissing:
				response = rules.MissingAuthorization()
			case rules.BearerMalformed:
				response = rules.InvalidAuthorization()
			case rules.BearerOK:
				uid, isAdmin := strings.CutPrefix(token, v.AdminKey)
				if isAdmin && uid != "" {
					if tc.Python.Returned != uid {
						t.Fatalf("Go accepts %q, Python returned %v", uid, tc.Python.Returned)
					}
					return
				}
				response = rules.InvalidAuthorization()
			}
			if response.Status != tc.Python.Status || !sameJSON(t, response.Body(), map[string]any{"detail": tc.Python.Detail}) {
				t.Fatalf("Go %d, Python %d %v", response.Status, tc.Python.Status, tc.Python.Detail)
			}
		})
	}
}

// Reproduces verify_configured_cloud_tasks_oidc, backend/utils/cloud_tasks.py:745-776.
func TestOIDCRefusalsMatchPython(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	problems := map[string]rules.OIDCProblem{
		"not configured": rules.OIDCNotConfigured, "no invoker configured": rules.OIDCNotConfigured,
		"no authorization header": rules.OIDCMissingBearer, "not a bearer": rules.OIDCMissingBearer,
		"lower-case scheme": rules.OIDCMissingBearer, "token refused": rules.OIDCInvalidToken,
		"another identity": rules.OIDCUnexpectedIdentity, "email not verified": rules.OIDCUnexpectedIdentity,
	}
	for _, tc := range v.OIDC {
		t.Run(tc.Name, func(t *testing.T) {
			t.Parallel()
			reachedIdentity := tc.Name == "another identity" || tc.Name == "email not verified" || tc.Name == "accepted"
			if reachedIdentity {
				if tc.Claims == nil {
					t.Fatal("the recorded case has no claims")
				}
				accepted := rules.OIDCIdentity(tc.Claims.Email, tc.Claims.Verified, tc.Invoker)
				if accepted != (tc.Python.Status == 0) {
					t.Fatalf("identity accepted = %v, Python status %d", accepted, tc.Python.Status)
				}
			}
			if tc.Python.Status == 0 {
				return
			}
			problem, ok := problems[tc.Name]
			if !ok {
				t.Fatalf("no Go problem mapped for recorded case %q", tc.Name)
			}
			response := rules.OIDCRefused(problem)
			if response.Status != tc.Python.Status || !sameJSON(t, response.Body(), map[string]any{"detail": tc.Python.Detail}) {
				t.Fatalf("Go %d %v, Python %d %v", response.Status, response.Body(), tc.Python.Status, tc.Python.Detail)
			}
		})
	}
}

// Reproduces the two admin-key refusals: backend/routers/fair_use_admin.py:117-118 and
// backend/routers/announcements.py:213-215.
func TestAdminRefusedNamesTheHeaderThatWasSent(t *testing.T) {
	t.Parallel()
	if got := rules.AdminRefused(true); got.Status != 403 || !sameJSON(t, got.Body(), map[string]any{"detail": "Invalid admin key"}) {
		t.Fatalf("X-Admin-Key refusal: %+v", got)
	}
	if got := rules.AdminRefused(false); got.Status != 403 || !sameJSON(t, got.Body(), map[string]any{"detail": "You are not authorized to perform this action"}) {
		t.Fatalf("secret-key refusal: %+v", got)
	}
}

func TestStatusClassIsBounded(t *testing.T) {
	t.Parallel()
	for status, want := range map[int]string{200: "2xx", 204: "2xx", 301: "3xx", 404: "4xx", 499: "4xx", 500: "5xx", 599: "5xx", 0: "other", 99: "other", 600: "other", -1: "other"} {
		if got := rules.StatusClass(status); got != want {
			t.Errorf("StatusClass(%d) = %q, want %q", status, got, want)
		}
	}
}

func TestClientAddress(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name      string
		remote    string
		forwarded []string
		hops      int
		want      string
	}{
		{"with no trusted proxy the connection's host is the client", "203.0.113.9:4411", []string{"198.51.100.1"}, 0, "203.0.113.9"},
		{"one trusted proxy means the last forwarded entry", "10.0.0.1:1", []string{"198.51.100.1, 203.0.113.7"}, 1, "203.0.113.7"},
		{"two trusted proxies skip the nearest entry", "10.0.0.1:1", []string{"198.51.100.1, 203.0.113.7"}, 2, "198.51.100.1"},
		{"a client cannot push its own entry past the trusted hops", "10.0.0.1:1", []string{"6.6.6.6", "198.51.100.1, 203.0.113.7"}, 1, "203.0.113.7"},
		{"a header shorter than the trusted hops falls back to the connection", "10.0.0.1:1", []string{"198.51.100.1"}, 2, "10.0.0.1"},
		{"a forwarded entry longer than any address is not used as a key", "10.0.0.1:1", []string{strings.Repeat("9", 65)}, 1, "10.0.0.1"},
		{"an IPv6 connection loses its brackets and port", "[2001:db8::1]:443", nil, 0, "2001:db8::1"},
		{"an address with no port is used as it is", "2001:db8::1", nil, 0, "2001:db8::1"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := rules.ClientAddress(tc.remote, tc.forwarded, tc.hops); got != tc.want {
				t.Fatalf("got %q, want %q", got, tc.want)
			}
		})
	}
}
