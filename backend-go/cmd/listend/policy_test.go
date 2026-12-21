package main

import (
	"context"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
)

const validPolicy = `{"version":2,"stage":"prod","project":"based-hardware","database":"omi-uc1",
"issued_at":"2026-12-21T00:00:00Z","expires_at":"2026-12-21T01:00:00Z",
"producer_reconnect":true,"directory_routing":"off","account_cutover":"off",
 "fresh":{"intake":"mobile_batch","mobile_percent":100,"batch_fallback_percent":42.5,
 "owner_overrides":"firestore_only","v3_stage":"beta","v3_holdout":true}}`

func policyNow() time.Time { return time.Date(2026, 12, 21, 0, 0, 0, 0, time.UTC) }

func policyFixture(t *testing.T, value string) string {
	t.Helper()
	name := filepath.Join(t.TempDir(), "policy.json")
	if err := os.WriteFile(name, []byte(value), 0600); err != nil {
		t.Fatal(err)
	}
	return name
}

func TestDirectPolicyRequiresExplicitCompatibleSnapshot(t *testing.T) {
	t.Setenv("OMI_ENV_STAGE", "prod")
	t.Setenv("OMI_DEPLOYMENT", "")
	for _, raw := range []string{
		"", "{}", "null", "{", validPolicy + "{}", validPolicy + strings.Repeat(" ", 16384),
		strings.Replace(validPolicy, "{", `{"extra":1,`, 1),
		strings.Replace(validPolicy, "{", `{"stage":"prod",`, 1),
		strings.Replace(validPolicy, `"version":2`, `"version":99`, 1),
		strings.Replace(validPolicy, "based-hardware", "different", 1),
		strings.Replace(validPolicy, "omi-uc1", "(default)", 1),
		strings.Replace(validPolicy, `"prod"`, `"dev"`, 1),
		strings.Replace(validPolicy, "T00:", "T00:01:", 1),
		strings.Replace(validPolicy, "T00:00", "T00:01", 1),
		strings.Replace(validPolicy, "T01:", "T00:", 1),
		strings.Replace(validPolicy, "true", "false", 1),
		strings.Replace(validPolicy, "off", "serve", 1),
		strings.Replace(validPolicy, `"account_cutover":"off"`, `"account_cutover":"on"`, 1),
	} {
		if _, ok := loadPolicy(policyFixture(t, raw), "based-hardware", "omi-uc1", policyNow()); ok {
			t.Fatalf("accepted incompatible snapshot %.150s", raw)
		}
	}
}

func TestDirectPolicyReadinessAndRevocation(t *testing.T) {
	t.Setenv("OMI_ENV_STAGE", "prod")
	t.Setenv("OMI_DEPLOYMENT", "")
	wall := &clock.Fixed{T: policyNow()}
	s := &server{wall: wall, verifier: &firebaseauth.Verifier{}, model: &trackingModel{},
		prepareBatch: func(context.Context, string, *http.Request) (listen.Batch, bool) { return listen.Batch{}, false }}
	check := func(status int, direct bool) {
		t.Helper()
		w := httptest.NewRecorder()
		s.ready(w, nil)
		if w.Code != status || s.directAvailable() != direct {
			t.Fatalf("readiness %d direct %v", w.Code, s.directAvailable())
		}
	}
	check(http.StatusOK, false)
	s.directPercent = 1
	check(http.StatusServiceUnavailable, false)
	name := policyFixture(t, validPolicy)
	pin, ok := loadPolicy(name, "based-hardware", "omi-uc1", wall.Now())
	if !ok {
		t.Fatal("valid policy rejected")
	}
	s.policy = pin
	check(http.StatusOK, true)
	wall.T = wall.T.Add(time.Hour)
	check(http.StatusServiceUnavailable, false)
	wall.T = policyNow()
	if err := os.WriteFile(name, []byte(validPolicy+" "), 0600); err != nil {
		t.Fatal(err)
	}
	check(http.StatusServiceUnavailable, false)
	if err := os.Remove(name); err != nil {
		t.Fatal(err)
	}
	check(http.StatusServiceUnavailable, false)
	if _, ok := loadPolicy(name, "based-hardware", "omi-uc1", wall.Now()); ok {
		t.Fatal("missing policy accepted")
	}
	s.directPercent = 0
	check(http.StatusOK, false)
}
