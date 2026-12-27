package apidreplay

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/dreamcohortstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/dreamcohort"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestDreamCohort(t *testing.T) {
	dir := unpackCases(t, "dream-cohort")
	auth := make(apix.Authenticators)
	auth[apix.AuthFirebaseUser] = dreamcohort.Firebase{Authenticator: cohortIdentity{}}
	replay(t, dir, func(t *testing.T, e env) apix.Unit {
		t.Helper()
		enabled := dreamcohort.Enabled(e.Variables["DREAM_AGENT_ENABLED"], e.Variables["CAPTURE_COVERAGE_MODE"])
		return dreamcohort.Unit(dreamcohortstore.New(e.Docs, e.Clock, enabled))
	}, func(d *apitest.Deps) {
		d.Auth = auth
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

type cohortIdentity struct{}

func (cohortIdentity) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	if uid, ok := strings.CutPrefix(in.Header("Authorization"), "Bearer synthetic-"); ok && strings.HasPrefix(uid, caseUID) {
		return apix.Principal{Class: class, Tenant: uid}, nil
	}
	return (memoryIdentity{}).Authenticate(ctx, class, in)
}
