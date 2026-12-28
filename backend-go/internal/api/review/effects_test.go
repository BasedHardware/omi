package review_test

import (
	"log/slog"
	"slices"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestMountReadOnly(t *testing.T) {
	t.Parallel()

	for _, enabled := range []bool{false, true} {
		checkReads(t, review.ConversationEntities(nil, enabled), []string{"GET /v1/conversations/{conversation_id}/entities"})
		for _, other := range []bool{false, true} {
			checkReads(t, review.Unit(nil, enabled, func() bool { return other }), []string{"GET /v1/entities", "GET /v1/review/open-loops"})
			checkReads(t, review.ChangesUnit(journalReader{}, spaceReader{}, enabled, other), []string{"GET /v1/review/changes", "GET /v1/spaces/{sid}/changes"})
		}
	}
}

func checkReads(t *testing.T, u apix.Unit, want []string) {
	t.Helper()
	var got []string
	for _, r := range u.Routes {
		if r.Policy.Effect != apix.EffectPureRead {
			t.Fatalf("%s effect = %v", r.Pattern, r.Policy.Effect)
		}
		got = append(got, r.Method+" "+r.Pattern)
	}
	slices.Sort(got)
	if !slices.Equal(got, want) {
		t.Fatalf("routes = %v, want %v", got, want)
	}
	if err := mountServer(t).MountReadOnly(u, nil); err != nil {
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
