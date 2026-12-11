package stagedtasks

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

func TestMountReadOnly(t *testing.T) {
	t.Parallel()
	base, err := Unit(struct{ Reader }{}, clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	if err = mountServer(t).MountReadOnly(base, nil); err != nil {
		t.Fatal(err)
	}
	u, err := WithResolution(base, &resolutionStub{})
	if err != nil {
		t.Fatal(err)
	}
	want := map[string]apix.Effect{
		"GET /v1/staged-tasks":                                    apix.EffectPureRead,
		"POST /v1/staged-tasks/migrate":                           apix.EffectPureRead,
		"POST /v1/staged-tasks/migrate-conversation-items":        apix.EffectPureRead,
		"POST /v1/action-items/restore-legacy-conversation-items": apix.EffectPureRead,
		"GET /v1/candidates":                                      apix.EffectPureRead,
		"GET /v1/candidates/control":                              apix.EffectPureRead,
		"GET /v1/candidates/{candidate_id}":                       apix.EffectPureRead,
		"POST /v1/candidates/migrate-staged":                      apix.EffectPureRead,
		"POST /v1/candidates/{candidate_id}/reject":               apix.EffectMutation,
		"POST /v1/candidates/{candidate_id}/expire":               apix.EffectMutation,
	}
	s := mountServer(t)
	reads := u
	reads.Routes = nil
	allowCache := func(string, string) bool { return true }
	for _, r := range u.Routes {
		key := r.Method + " " + r.Pattern
		effect, ok := want[key]
		if !ok || r.Policy.Effect != effect {
			t.Fatalf("%s effect = %v, want %v (listed %t)", key, r.Policy.Effect, effect, ok)
		}
		delete(want, key)
		if effect == apix.EffectPureRead {
			reads.Routes = append(reads.Routes, r)
			continue
		}
		single := u
		single.Routes = []apix.Route{r}
		err := s.MountReadOnly(single, allowCache)
		var refusal *apix.MountError
		if !errors.As(err, &refusal) || !strings.Contains(err.Error(), key+": Policy.Effect") {
			t.Fatalf("%s: expected effect refusal, got %v", key, err)
		}
	}
	if len(want) != 0 {
		t.Fatalf("missing routes: %v", want)
	}
	if err := s.MountReadOnly(u, allowCache); err == nil {
		t.Fatal("mixed unit mounted")
	}
	// Reuse the server to catch partial registration of the rejected unit.
	if err := s.MountReadOnly(reads, nil); err != nil {
		t.Fatal(err)
	}
}

func mountServer(t *testing.T) *apix.Server {
	t.Helper()
	admin, err := apix.NewAdminKey(apitest.TestAdminKey, true)
	if err != nil {
		t.Fatal(err)
	}
	cfg := apix.Config{Timeouts: apix.DefaultTimeouts(), MaxSeries: 4096, LogSalt: []byte("mount-test-salt-0123")}
	auth := make(apix.Authenticators)
	auth[apix.AuthFirebaseUser] = admin
	auth[apix.AuthAdminKeyUID] = admin
	s, err := apix.New(cfg, auth, apitest.OpenGate{}, apitest.Unlimited{}, prometheus.NewRegistry(), clock.System{}, slog.New(slog.DiscardHandler))
	if err != nil {
		t.Fatal(err)
	}
	return s
}
