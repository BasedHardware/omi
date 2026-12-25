package apix_test

import (
	"context"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestReadOnlyRejectsActivityWritingGETAtomically(t *testing.T) {
	t.Parallel()
	s := newServer(t).server
	p := userPolicy()
	p.Effect = apix.EffectPureRead
	read := route("GET", "/profile", p, echo)
	p.Effect = apix.EffectMutation
	var activity []string
	recent := route("GET", "/recent", p, func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		activity = append(activity, c.Tenant())
		return echo(ctx, c, in)
	})
	u := unitOf(read, recent)
	if err := s.MountReadOnly(u, func(string, string) bool { return true }); err == nil || !strings.Contains(err.Error(), "GET /recent") {
		t.Fatalf("activity GET: %v", err)
	}
	if err := s.Mount(u); err != nil {
		t.Fatal(err)
	}
}

func TestReadOnlyRequiresExplicitEffectsAndCacheApproval(t *testing.T) {
	t.Parallel()
	for _, effect := range []apix.Effect{apix.EffectUnclassified, apix.EffectReadWithCache, apix.Effect(255)} {
		s := newServer(t).server
		p := userPolicy()
		p.Effect = effect
		u := unitOf(route("GET", "/read", p, echo))
		if err := s.MountReadOnly(u, nil); err == nil {
			t.Fatalf("accepted %d", effect)
		}
		if (s.Mount(u) == nil) != (effect != 255) {
			t.Fatalf("full mount effect %d", effect)
		}
	}
	p := userPolicy()
	p.Effect = apix.EffectPureRead
	read := route("GET", "/read", p, echo)
	p.Effect = apix.EffectReadWithCache
	u := unitOf(read, route("GET", "/cached", p, echo))
	s := newServer(t).server
	if err := s.MountReadOnly(u, func(method, path string) bool { return method == "GET" && path == "/cached" }); err != nil {
		t.Fatal(err)
	}
}
