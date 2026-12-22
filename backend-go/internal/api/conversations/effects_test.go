package conversations

import (
	"errors"
	"log/slog"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestMountReadOnlyEffects(t *testing.T) {
	t.Parallel()
	u := Unit(unusedReader{}, clock.Fixed{})
	if len(u.Routes) != 8 {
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
	reads := u
	reads.Routes = nil
	for _, r := range u.Routes {
		want := apix.EffectMutation
		switch r.Pattern {
		case "/v1/conversations", "/v1/conversations/count", "/v1/conversations/hidden-noise-counts", "/v1/conversations/{conversation_id}":
			want = apix.EffectPureRead
			reads.Routes = append(reads.Routes, r)
		}
		if r.Policy.Effect != want {
			t.Errorf("%s effect = %v, want %v", r.Pattern, r.Policy.Effect, want)
		}
	}
	err = server.MountReadOnly(u, func(string, string) bool { return true })
	refused, ok := errors.AsType[*apix.MountError](err)
	if !ok || len(refused.Problems) != 4 || len(reads.Routes) != 4 {
		t.Fatalf("expected four lock recovery refusals, got %v", err)
	}
	if err := server.MountReadOnly(reads, nil); err != nil {
		t.Fatal(err)
	}
}
