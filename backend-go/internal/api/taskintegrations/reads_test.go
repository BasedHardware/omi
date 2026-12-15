package taskintegrations

import (
	"log/slog"
	"net/http"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// The wave 3 subset is exactly the two status GETs, matches its declaration
// route for route and mounts read-only. The debug read stays out.
func TestReadsSubsetMountsReadOnly(t *testing.T) {
	t.Parallel()
	if _, err := ReadsUnit(nil); err == nil {
		t.Fatal("accepted missing port")
	}
	unit, err := ReadsUnit(struct{ StatusReads }{})
	if err != nil {
		t.Fatal(err)
	}
	declared := ReadsDeclaration()
	want := []string{"/v1/task-integrations", "/v1/task-integrations/default"}
	if unit.Name != ReadsName || declared.Name != ReadsName || len(unit.Routes) != len(want) || len(declared.Routes) != len(want) {
		t.Fatalf("unit %+v, declaration %+v", unit, declared)
	}
	for i, r := range unit.Routes {
		d := declared.Routes[i]
		if r.Method != http.MethodGet || r.Pattern != want[i] || d.Method != r.Method || d.Pattern != r.Pattern ||
			r.Policy.Effect != apix.EffectPureRead || d.Policy.Effect != r.Policy.Effect ||
			r.Policy.AuthActivity != apix.AuthReadOnly || d.Policy.AuthActivity != apix.AuthReadOnly {
			t.Fatalf("route %d: %+v, declared %+v", i, r, d)
		}
	}
	apitest.CheckPolicies(t, unit)
	admin, err := apix.NewAdminKey(apitest.TestAdminKey, true)
	if err != nil {
		t.Fatal(err)
	}
	auth := make(apix.Authenticators)
	auth[apix.AuthFirebaseUser], auth[apix.AuthAdminKeyUID] = admin, admin
	cfg := apix.Config{Timeouts: apix.DefaultTimeouts(), MaxSeries: 10000, LogSalt: []byte("task-integrations-test-salt")}
	server, err := apix.New(cfg, auth, apitest.OpenGate{}, apitest.Unlimited{}, prometheus.NewRegistry(), clock.Fixed{}, slog.New(slog.DiscardHandler))
	if err != nil {
		t.Fatal(err)
	}
	if err := server.MountReadOnly(unit, nil); err != nil {
		t.Fatal(err)
	}
}
