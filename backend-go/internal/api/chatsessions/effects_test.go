package chatsessions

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
	u := Unit(struct{ SessionStore }{}, struct{ MessageStore }{})
	want := map[string]apix.Effect{
		"GET /v2/chat-sessions":                 apix.EffectPureRead,
		"GET /v2/chat-sessions/{session_id}":    apix.EffectPureRead,
		"GET /v2/desktop/messages":              apix.EffectReadWithCache,
		"GET /v2/desktop/messages/reconcile":    apix.EffectReadWithCache,
		"GET /v1/users/stats/chat-messages":     apix.EffectPureRead,
		"POST /v2/chat-sessions":                apix.EffectMutation,
		"PATCH /v2/chat-sessions/{session_id}":  apix.EffectMutation,
		"DELETE /v2/chat-sessions/{session_id}": apix.EffectMutation,
		"DELETE /v2/desktop/messages":           apix.EffectMutation,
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
		if effect == apix.EffectReadWithCache {
			if err := s.MountReadOnly(single, nil); err == nil {
				t.Fatalf("%s mounted without cache approval", key)
			}
			if err := mountServer(t).MountReadOnly(single, func(method, pattern string) bool { return method+" "+pattern == key }); err != nil {
				t.Fatal(err)
			}
			continue
		}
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
