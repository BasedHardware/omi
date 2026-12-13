package entitlements

import (
	"log/slog"
	"slices"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestMountReadOnlyEffects(t *testing.T) {
	t.Parallel()
	u := Unit(Ports{})
	if len(u.Routes) != 6 {
		t.Fatalf("got %d routes", len(u.Routes))
	}
	admin, err := apix.NewAdminKey(apitest.TestAdminKey, true)
	if err != nil {
		t.Fatal(err)
	}
	auth := make(apix.Authenticators)
	auth[apix.AuthFirebaseUser] = admin
	auth[apix.AuthAdminKeyUID] = admin
	server, err := apix.New(
		apix.Config{Timeouts: apix.DefaultTimeouts(), MaxSeries: u.Series(), LogSalt: []byte("read-only-test-salt")},
		auth,
		apitest.OpenGate{}, apitest.Unlimited{}, prometheus.NewRegistry(), clock.Fixed{}, slog.New(slog.DiscardHandler))
	if err != nil {
		t.Fatal(err)
	}
	for _, r := range u.Routes {
		if !slices.Equal(r.Policy.Auth, []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}) {
			t.Errorf("%s auth = %v", r.Pattern, r.Policy.Auth)
		}
		if r.Policy.Effect != apix.EffectPureRead {
			t.Errorf("%s %s effect = %v, want pure read", r.Method, r.Pattern, r.Policy.Effect)
		}
	}
	if err := server.MountReadOnly(u, nil); err != nil {
		t.Fatal(err)
	}
}
