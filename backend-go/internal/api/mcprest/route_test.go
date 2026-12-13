package mcprest_test

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

const (
	goalsPath = "/v1/mcp/goals"
	itemsPath = "/v1/mcp/action-items"
	syncPath  = itemsPath + "?updated_since=2026-01-01T00:00:00Z"
	tenant    = "uid-test-mcp"
)

type services struct {
	log                          []string
	touchErr, storeErr, limitErr error
	count                        *apix.Count
	goals, rows                  []mcprest.Document
	resume                       *mcprest.Keyset
	filter                       mcprest.ListQuery
	after                        *mcprest.Keyset
	inactive                     bool
}

func (s *services) Touch(_ context.Context, _ apix.Call, _ mcprest.KeyRef) error {
	s.log = append(s.log, "touch")
	return s.touchErr
}

func (s *services) Take(_ context.Context, _ apix.Call, limit apix.RateLimit, key string) (apix.Count, error) {
	s.log = append(s.log, "limiter")
	if limit != (apix.RateLimit{Name: "mcp:read", Subject: apix.SubjectAppKey, Max: 300, Window: time.Hour, Outage: apix.OutageRefuse}) ||
		key != "mcp:"+tenant+":mcp-api:key-1" {
		return apix.Count{}, errors.New("incorrect MCP counter configuration")
	}
	if s.count != nil {
		return *s.count, s.limitErr
	}
	return apix.Count{Current: 1, Max: 300}, s.limitErr
}

func (s *services) StoredList(_ context.Context, _ apix.Call, inactive bool) ([]mcprest.Document, error) {
	s.log = append(s.log, "goals")
	s.inactive = inactive
	return s.goals, s.storeErr
}

func (s *services) List(_ context.Context, _ apix.Call, q mcprest.ListQuery) ([]mcprest.Document, error) {
	s.log = append(s.log, "list")
	s.filter = q
	return s.rows, s.storeErr
}

func (s *services) SyncPage(_ context.Context, _ apix.Call, _ time.Time, after *mcprest.Keyset, _ int) ([]mcprest.Document, *mcprest.Keyset, error) {
	s.log = append(s.log, "sync")
	s.after = after
	return s.rows, s.resume, s.storeErr
}

type authFunc func(context.Context, apix.AuthClass, apix.Input) (apix.Principal, *apix.Error)

func (fn authFunc) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	return fn(ctx, class, in)
}

type gateFunc func(context.Context, string) (apix.Marker, error)

func (fn gateFunc) Status(ctx context.Context, uid string) (apix.Marker, error) {
	return fn(ctx, uid)
}

func request(t *testing.T, deps mcprest.Deps, auth apix.Authenticator, gate apix.Gate, path string) *httptest.ResponseRecorder {
	t.Helper()
	unit, err := mcprest.Unit(deps)
	if err != nil {
		t.Fatal(err)
	}
	for _, route := range unit.Routes {
		if route.Policy.Effect != apix.EffectMutation {
			t.Fatalf("%s can update last_used_at", route.Pattern)
		}
	}
	authenticators := make(apix.Authenticators)
	authenticators[apix.AuthMCPKey] = auth
	kit, err := apitest.Mount(unit, apitest.Deps{
		Gate: gate, Limiter: apitest.Unlimited{}, Auth: authenticators,
	})
	if err != nil {
		t.Fatal(err)
	}
	rec := httptest.NewRecorder()
	kit.Handler().ServeHTTP(rec, httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil))
	return rec
}

func serve(t *testing.T, s *services, path string, scopes []string, fresh, deleting bool) *httptest.ResponseRecorder {
	t.Helper()
	deps := mcprest.Deps{
		Goals: s, ActionItems: s, KeyUse: s, Limits: s,
		Key: func(context.Context, apix.Call) (mcprest.KeyRef, bool) {
			return mcprest.KeyRef{ID: "key-1", App: "mcp-api", Fresh: fresh}, true
		},
	}
	auth := authFunc(func(_ context.Context, class apix.AuthClass, _ apix.Input) (apix.Principal, *apix.Error) {
		s.log = append(s.log, "auth")
		return apix.Principal{Class: class, Tenant: tenant, Scopes: scopes, RateKey: "mcp:" + tenant + ":mcp-api:key-1"}, nil
	})
	gate := gateFunc(func(context.Context, string) (apix.Marker, error) {
		s.log = append(s.log, "gate")
		return apix.Marker{Exists: deleting, Status: "in_progress"}, nil
	})
	return request(t, deps, auth, gate, path)
}

func TestTouchOrderForEveryPath(t *testing.T) {
	t.Parallel()
	for _, route := range []struct{ path, store string }{{goalsPath, "goals"}, {itemsPath, "list"}, {syncPath, "sync"}} {
		for _, tc := range []struct {
			name   string
			fresh  bool
			err    error
			status int
			calls  []string
		}{
			{"fresh", true, nil, 200, []string{"touch", route.store}},
			{"cached", false, nil, 200, []string{route.store}},
			{"revoked", true, mcprest.ErrKeyRevoked, 401, []string{"touch"}},
			{"unavailable", true, mcprest.ErrAuthUnavailable, 503, []string{"touch"}},
			{"error", true, errors.New("storage failure"), 500, []string{"touch"}},
		} {
			t.Run(route.store+"/"+tc.name, func(t *testing.T) {
				t.Parallel()
				s := &services{touchErr: tc.err}
				path := route.path
				if tc.err != nil && route.store != "goals" {
					separator := "?"
					if strings.Contains(path, "?") {
						separator = "&"
					}
					path += separator + "cursor=invalid"
				}
				got := serve(t, s, path, []string{"goals.read", "action_items.read"}, tc.fresh, false)
				want := append([]string{"auth", "gate", "limiter"}, tc.calls...)
				if got.Code != tc.status || !slices.Equal(s.log, want) || got.Header().Get("X-Next-Cursor") != "" {
					t.Fatalf("status=%d log=%v cursor=%q body=%s", got.Code, s.log, got.Header().Get("X-Next-Cursor"), got.Body)
				}
				if tc.err != nil && !strings.HasPrefix(got.Body.String(), `{"detail":`) {
					t.Fatalf("expected only refusal, got %s", got.Body)
				}
				if errors.Is(tc.err, mcprest.ErrAuthUnavailable) && got.Header().Get("Retry-After") != "1" {
					t.Fatalf("retry header %v", got.Header())
				}
			})
		}
	}
}

func TestScopeAndGatePrecedeLimiter(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name, path string
		scopes     []string
		deleting   bool
		detail     string
	}{
		{"nil", goalsPath, nil, false, "Insufficient permissions. Required scope: goals.read"},
		{"empty-goals", goalsPath, []string{}, false, "Insufficient permissions. Required scope: goals.read"},
		{"empty-items", itemsPath, []string{}, false, "Insufficient permissions. Required scope: action_items.read"},
		{"other-scope", itemsPath, []string{"goals.read"}, false, "Insufficient permissions. Required scope: action_items.read"},
		{"gate", goalsPath, nil, true, "delet"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			s := &services{}
			got := serve(t, s, tc.path, tc.scopes, true, tc.deleting)
			if got.Code != 403 || !slices.Equal(s.log, []string{"auth", "gate"}) || !strings.Contains(got.Body.String(), tc.detail) {
				t.Fatalf("status=%d calls=%v body=%s", got.Code, s.log, got.Body)
			}
		})
	}
}

func TestLimiterAndIndexRefusals(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name   string
		setup  func(*services)
		status int
		retry  string
	}{
		{"spent", func(s *services) { s.count = &apix.Count{Current: 301, Max: 300, TTLSeconds: 17} }, 429, "17"},
		{"outage", func(s *services) { s.limitErr = errors.New("offline") }, 503, ""},
		{"index", func(s *services) { s.storeErr = mcprest.ErrIndexBuilding }, 503, "60"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			s := &services{}
			tc.setup(s)
			got := serve(t, s, syncPath, []string{"action_items.read"}, true, false)
			if got.Code != tc.status || got.Header().Get("Retry-After") != tc.retry {
				t.Fatalf("status=%d header=%v body=%s", got.Code, got.Header(), got.Body)
			}
		})
	}
}

func TestListQueryLimits(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		params        string
		limit, offset int
	}{
		{"limit=-1&offset=-1", 2, 0},
		{"limit=4&limit=5_01.00&offset=9223372036854775807", 501, 2000},
		{"limit=1&offset=1999", 2, 1999},
	} {
		s := &services{}
		rec := serve(t, s, itemsPath+"?"+tc.params, []string{"action_items.read"}, true, false)
		if rec.Code != 200 || s.filter.Limit != tc.limit || s.filter.Offset != tc.offset {
			t.Errorf("%s: %d %+v", tc.params, rec.Code, s.filter)
		}
	}
}

func TestDateValidationDetails(t *testing.T) {
	t.Parallel()
	for raw, msg := range map[string]string{
		"bad":                   "input is too short",
		"2026-02-29":            "day value is outside expected range",
		"2026-13-01":            "month value is outside expected range of 1-12",
		"2026/01/01":            "invalid date separator, expected `-`",
		"2026-01-01T00:00Z0000": "unexpected extra characters at the end of the input",
		"0000-01-01":            "year 0 is out of range",
	} {
		s := &services{}
		rec := serve(t, s, itemsPath+"?due_start_date="+raw, []string{"action_items.read"}, true, false)
		if rec.Code != 422 || !strings.Contains(rec.Body.String(), `"ctx":{"error":"`+msg+`"}`) || !slices.Equal(s.log, []string{"auth", "gate", "limiter", "touch"}) {
			t.Errorf("%s: %d %s %v", raw, rec.Code, rec.Body, s.log)
		}
	}
}

func TestMountWithOAuthReadPolicy(t *testing.T) {
	s := &services{}
	unit, err := mcprest.Unit(mcprest.Deps{Goals: s, ActionItems: s, KeyUse: s, Limits: s,
		Key: func(context.Context, apix.Call) (mcprest.KeyRef, bool) { return mcprest.KeyRef{}, false }})
	if err != nil {
		t.Fatal(err)
	}
	auth := make(apix.Authenticators)
	auth[apix.AuthMCPKey] = authFunc(func(context.Context, apix.AuthClass, apix.Input) (apix.Principal, *apix.Error) {
		return apix.Principal{}, mcprest.UnknownKey()
	})
	kit := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, Auth: auth})
	// API units cannot import each other. Mirror the app-key declaration in mcpoauth.mcpLimit.
	route := unit.Routes[0]
	route.Pattern = "/v1/mcp/conversations"
	route.Policy.RateLimit = apix.RateLimit{Name: "mcp:read", Subject: apix.SubjectAppKey, Max: 300, Window: time.Hour, Outage: apix.OutageRefuse}
	if err = kit.Server.Mount(apix.Unit{Name: "oauth", Reasons: unit.Reasons, Routes: []apix.Route{route}}); err != nil {
		t.Fatal(err)
	}
}
