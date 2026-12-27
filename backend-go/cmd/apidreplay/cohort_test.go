package apidreplay

import (
	"bytes"
	"context"
	"encoding/json"
	"log/slog"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/dreamcohortstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/dreamcohort"
	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestDreamCohort(t *testing.T) {
	dir := unpackCases(t, "dream-cohort")
	auth := supportAuth(t, parityCase{})
	replay(t, dir, func(t *testing.T, e env) apix.Unit {
		t.Helper()
		enabled := dreamcohort.Enabled(e.Variables["DREAM_AGENT_ENABLED"], e.Variables["CAPTURE_COVERAGE_MODE"])
		return dreamcohort.Unit(dreamcohortstore.New(e.Docs, e.Clock, enabled))
	})
	// The shared replay decodes JSON numbers as float64. Compare the validation
	// echoes separately so 1.0 cannot become 1 and large integers stay exact.
	kit := apitest.Open(t, dreamcohort.Unit(nil), apitest.Deps{
		Auth: auth, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity,
	})
	files, err := filepath.Glob(filepath.Join(dir, "dream-*.json"))
	if err != nil {
		t.Fatal(err)
	}
	for _, file := range files {
		raw, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		var c parityCase
		dec := json.NewDecoder(bytes.NewReader(raw))
		dec.UseNumber()
		if err := dec.Decode(&c); err != nil {
			t.Fatal(err)
		}
		if c.Then.Status != 422 {
			continue
		}
		got := httptest.NewRecorder()
		kit.Handler().ServeHTTP(got, request(t, c))
		var body any
		dec = json.NewDecoder(got.Body)
		dec.UseNumber()
		if err := dec.Decode(&body); err != nil || !same(t, body, c.Then.Body) {
			t.Errorf("%s: validation JSON differs from Python: %s", c.ID, compact(t, body))
		}
	}
}

func supportAuth(t *testing.T, c parityCase) apix.Authenticators {
	t.Helper()
	admin, err := apix.NewAdminKey(apitest.TestAdminKey, c.Given.Variables["ADMIN_KEY_AUTH_ENABLED"] != "false")
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(c.ID, "impersonate") {
		var audit bytes.Buffer
		admin.WithAuditLogger(slog.New(slog.NewJSONHandler(&audit, nil)))
		t.Cleanup(func() {
			want := 0
			if c.Then.Status < 300 {
				want = 1
			}
			if bytes.Count(audit.Bytes(), []byte(`"event":"admin_key_impersonation"`)) != want || bytes.Contains(audit.Bytes(), []byte(apitest.TestAdminKey)) {
				t.Error("unexpected impersonation audit count or key disclosure")
			}
		})
	}
	auth := make(apix.Authenticators)
	auth[apix.AuthFirebaseUser] = dreamcohort.Firebase{Authenticator: cohortIdentity{}}
	auth[apix.AuthAdminKeyUID] = admin
	auth[apix.AuthAdminKey] = supportadmin.FairUseAdmin{Authenticator: admin}
	return auth
}

type cohortIdentity struct{}

func (cohortIdentity) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	if uid, ok := strings.CutPrefix(in.Header("Authorization"), "Bearer synthetic-"); ok && strings.HasPrefix(uid, caseUID) {
		return apix.Principal{Class: class, Tenant: uid}, nil
	}
	return (memoryIdentity{}).Authenticate(ctx, class, in)
}
