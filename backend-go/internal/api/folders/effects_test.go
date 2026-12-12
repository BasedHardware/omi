package folders

import (
	"errors"
	"log/slog"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestMountReadOnlyEffects(t *testing.T) {
	t.Parallel()
	u := Unit(Ports{})
	if len(u.Routes) != 9 {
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
	pure := map[string]bool{
		"GET /v1/folders/{folder_id}":               true,
		"GET /v1/folders/{folder_id}/conversations": true,
	}
	reads := u
	reads.Routes = nil
	mutations := make(map[string]bool)
	for _, r := range u.Routes {
		key := r.Method + " " + r.Pattern
		want := apix.EffectMutation
		if pure[key] {
			want = apix.EffectPureRead
			reads.Routes = append(reads.Routes, r)
		} else {
			mutations[key] = true
		}
		if r.Policy.Effect != want {
			t.Errorf("%s effect = %v, want %v", key, r.Policy.Effect, want)
		}
	}
	if !mutations["GET /v1/folders"] {
		t.Fatal("expected GET /v1/folders among mutations")
	}
	if len(reads.Routes) != len(pure) {
		t.Fatalf("missing read routes: %v", reads.Routes)
	}

	// Even blanket cache approval must reject every mutation in the mixed unit.
	err = server.MountReadOnly(u, func(string, string) bool { return true })
	refused, ok := errors.AsType[*apix.MountError](err)
	if !ok {
		t.Fatalf("expected mount refusal, got %v", err)
	}
	for _, problem := range refused.Problems {
		key, _, _ := strings.Cut(problem, ":")
		if !mutations[key] || !strings.Contains(problem, "Policy.Effect") {
			t.Errorf("unexpected refusal: %s", problem)
		}
		delete(mutations, key)
	}
	if len(mutations) != 0 {
		t.Errorf("mutations without refusal: %v", mutations)
	}

	// Reuse the server to catch partial registration on failure.
	if err := server.MountReadOnly(reads, nil); err != nil {
		t.Fatal(err)
	}
}
