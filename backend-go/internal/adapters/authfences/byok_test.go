package authfences

import (
	"context"
	"encoding/json"
	"errors"
	"maps"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/authfences/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	validatePath     = "/v1/auth-fences-test"
	recoveryTestPath = "/v1/users/budget-choice"
	testUID          = "uid-test-byok-enrolled"
)

type readState func(context.Context, docstore.Live) (rules.State, error)

func (s readState) BYOKState(ctx context.Context, live docstore.Live) (rules.State, error) {
	return s(ctx, live)
}

func noState(context.Context, docstore.Live) (rules.State, error) { return rules.State{}, nil }

func TestNewBYOKConfig(t *testing.T) {
	t.Parallel()
	store := readState(noState)
	c := clock.Fixed{}
	r := prometheus.NewRegistry()
	for _, tc := range []struct {
		name   string
		store  StateStore
		clock  clock.Clock
		reg    prometheus.Registerer
		pepper string
	}{
		{"nil store", nil, c, r, ""},
		{"nil clock", store, nil, r, ""},
		{"nil registerer", store, c, nil, ""},
		{"s7 non-UTF-8 pepper", store, c, r, "\xff"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if f, err := NewBYOK(tc.store, tc.pepper, tc.clock, tc.reg); f != nil || err == nil {
				t.Fatalf("invalid config yielded a fence=%t, err=%v", f != nil, err)
			}
		})
	}
	if f, err := Fences("", nil, c, r); len(f) != 0 || err == nil {
		t.Fatalf("missing root reader yielded %d fences, err=%v", len(f), err)
	}
	for _, pepper := range []string{"", " "} {
		if _, err := NewBYOK(store, pepper, c, prometheus.NewRegistry()); err != nil {
			t.Errorf("valid pepper rejected: %v", err)
		}
	}
	if _, err := NewBYOK(store, "", c, r); err != nil {
		t.Fatal(err)
	}
	var duplicate prometheus.AlreadyRegisteredError
	if f, err := NewBYOK(store, "", c, r); f != nil || !errors.As(err, &duplicate) {
		t.Fatalf("duplicate registration yielded a fence=%t, err=%v", f != nil, err)
	}
}

func TestRecoveryModeMounting(t *testing.T) {
	t.Parallel()
	fence, err := NewBYOK(readState(noState), "", clock.Fixed{}, prometheus.NewRegistry())
	if err != nil {
		t.Fatal(err)
	}
	deps := apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, Fences: []apix.Fence{fence}}
	for _, tc := range []struct {
		name, path string
		mode       apix.BYOKMode
	}{
		{"s5 recovery mode outside recovery", validatePath, apix.BYOKRecovery},
		{"s5 recovery path without recovery mode", recoveryTestPath, apix.BYOKValidate},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			route := byokRoute(tc.path, tc.mode, apix.AuthFirebaseUser)
			if _, err := apitest.Mount(byokTestUnit(route), deps); err == nil || !strings.Contains(err.Error(), "fence byok") {
				t.Fatalf("expected BYOK mount error, got %v", err)
			}
		})
	}
}

func pythonBYOK(t *testing.T) []byte {
	t.Helper()
	data, err := os.ReadFile(filepath.Join("..", "..", "..", "..", "backend", "utils", "byok.py"))
	if err != nil {
		t.Fatal(err)
	}
	return data
}

func TestProviderHeadersMatchPython(t *testing.T) {
	t.Parallel()
	block := regexp.MustCompile(`(?s)\bBYOK_HEADERS\s*=\s*\{([^}]*)\}`).FindSubmatch(pythonBYOK(t))
	if len(block) != 2 {
		t.Fatal("could not find Python BYOK headers")
	}
	want := map[string]string{}
	pattern := regexp.MustCompile(`^\s*['"]([^'"]+)['"]\s*:\s*['"]([^'"]+)['"]\s*$`)
	for entry := range strings.SplitSeq(string(block[1]), ",") {
		if strings.TrimSpace(entry) == "" {
			continue
		}
		pair := pattern.FindStringSubmatch(entry)
		if pair == nil {
			t.Fatalf("unrecognized Python BYOK header entry %q", entry)
		}
		want[pair[1]] = strings.ToLower(pair[2])
	}
	got := map[string]string{}
	for _, provider := range providerNames() {
		got[provider] = strings.ToLower(providerHeader(provider))
	}
	if !maps.Equal(got, want) {
		t.Fatalf("Go BYOK headers = %v, Python BYOK headers = %v", got, want)
	}
}

func TestRecoveryPathsMatchPython(t *testing.T) {
	t.Parallel()
	data := pythonBYOK(t)
	block := regexp.MustCompile(`(?s)_BYOK_RECOVERY_PATHS = frozenset\(\s*\{([^}]*)\}`).FindSubmatch(data)
	if len(block) != 2 {
		t.Fatal("could not find Python recovery paths")
	}
	var want []string
	for _, match := range regexp.MustCompile(`'([^']+)'`).FindAllSubmatch(block[1], -1) {
		want = append(want, string(match[1]))
	}
	slices.Sort(want)
	got := recoveryPaths()
	slices.Sort(got[:])
	if !slices.Equal(got[:], want) {
		t.Fatalf("Go recovery paths = %v, Python recovery paths = %v", got, want)
	}
}

func byokTestUnit(routes ...apix.Route) apix.Unit {
	return apix.Unit{Name: "byok", Routes: routes, Reasons: []apix.Reason{"fixture_error"}}
}

func byokRoute(path string, mode apix.BYOKMode, auth ...apix.AuthClass) apix.Route {
	return apix.Route{
		Method: http.MethodGet, Pattern: path,
		Policy: apix.Policy{
			Auth: auth, Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), BYOK: mode,
			Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone,
			Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainAuth,
		},
		Handle: func(_ context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
			body := map[string]any{"keys": call.Principal().Keys, "header": in.Header("X-BYOK-OpenAI")}
			return apix.Output{Body: body}, nil
		},
	}
}

func serveBYOK(ctx context.Context, h http.Handler, path, uid string, headers http.Header) *httptest.ResponseRecorder {
	request := httptest.NewRequestWithContext(ctx, http.MethodGet, path, nil)
	maps.Copy(request.Header, headers)
	request.Header.Set("Authorization", apitest.Bearer(uid))
	out := httptest.NewRecorder()
	h.ServeHTTP(out, request)
	return out
}

func wantKeys(t *testing.T, got *httptest.ResponseRecorder, want ...string) {
	t.Helper()
	var body struct {
		Keys   []string `json:"keys"`
		Header string   `json:"header"`
	}
	err := json.Unmarshal(got.Body.Bytes(), &body)
	if got.Code != http.StatusOK || err != nil || body.Header != "" || (body.Keys == nil) != (want == nil) || !slices.Equal(body.Keys, want) {
		t.Fatalf("response = %d %s, want provider names %v with no credential header", got.Code, got.Body, want)
	}
}

func fixedNow() time.Time { return time.Date(2026, 1, 15, 0, 0, 0, 0, time.UTC) }
