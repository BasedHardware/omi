package taskintegrations

import (
	"log/slog"
	"net/http"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestMountReadOnly(t *testing.T) {
	t.Parallel()
	admin, err := apix.NewAdminKey(apitest.TestAdminKey, true)
	if err != nil {
		t.Fatal(err)
	}
	cfg := apix.Config{Timeouts: apix.DefaultTimeouts(), MaxSeries: 10000, LogSalt: []byte("task-integrations-test-salt")}
	auth := make(apix.Authenticators)
	auth[apix.AuthFirebaseUser], auth[apix.AuthAdminKeyUID] = admin, admin
	server, err := apix.New(cfg, auth, apitest.OpenGate{}, apitest.Unlimited{}, prometheus.NewRegistry(), clock.Fixed{}, slog.New(slog.DiscardHandler))
	if err != nil {
		t.Fatal(err)
	}
	// MountReadOnly rejects a mixed unit atomically. Only the GET subset can be mounted.
	unit := Unit(struct{ Store }{}, clock.Fixed{}, nil)
	err = server.MountReadOnly(unit, nil)
	if err == nil {
		t.Fatal("accepted mixed unit")
	}
	reads := unit
	reads.Routes = nil
	for _, route := range unit.Routes {
		if route.Method == http.MethodGet {
			if route.Policy.Effect != apix.EffectPureRead {
				t.Errorf("expected pure read for %s", route.Pattern)
			}
			reads.Routes = append(reads.Routes, route)
			continue
		}
		key := route.Method + " " + route.Pattern
		if route.Policy.Effect != apix.EffectMutation || !strings.Contains(err.Error(), key) {
			t.Errorf("expected explicit mutation rejection for %s, got %v", key, err)
		}
	}
	if len(reads.Routes) != 3 || len(unit.Routes) != 8 {
		t.Fatalf("got %d reads among %d routes", len(reads.Routes), len(unit.Routes))
	}
	if err := server.MountReadOnly(reads, nil); err != nil {
		t.Fatal(err)
	}
}
