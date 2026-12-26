package apix_test

import (
	"context"
	"errors"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type admissionFenced interface{ AdmissionFenced() bool }

// fenced reports what the handler's call says about the admission-only fence.
func fencedHandler(saw *bool) apix.HandlerFunc {
	return func(_ context.Context, call apix.Call, _ apix.Input) (apix.Output, error) {
		a, ok := call.(admissionFenced)
		*saw = ok && a.AdmissionFenced()
		return apix.Output{Body: map[string]any{}}, nil
	}
}

func pureRead() apix.Policy {
	p := userPolicy()
	p.Effect, p.MaxBodyBytes = apix.EffectPureRead, apix.BodyNone
	return p
}

// Guard: the admission-only list admits only side-effect-free reads behind the gate. A listed
// route that could write (Firestore, a Redis cache or rate counter), record activity or skip
// the gate does not mount.
func TestAdmissionOnlyRouteMountsOnlyAsAPureReadBehindTheGate(t *testing.T) {
	t.Parallel()
	for name, edit := range map[string]func(*apix.Policy){
		"mutation":    func(p *apix.Policy) { p.Effect = apix.EffectMutation },
		"cache write": func(p *apix.Policy) { p.Effect = apix.EffectReadWithCache },
		"activity":    func(p *apix.Policy) { p.AuthActivity = apix.AuthWithActivityHooks },
		"gate open":   func(p *apix.Policy) { p.Deletion = apix.GateOpen },
		"rate counter": func(p *apix.Policy) {
			p.RateLimit = apix.RateLimit{Name: "conversations:search", Subject: apix.SubjectUID, Max: 60, Window: time.Hour, Outage: apix.OutageAllow}
		},
	} {
		policy := pureRead()
		edit(&policy)
		saw := false
		err := newServer(t, withConfig(func(cfg *apix.Config) { cfg.ActivityHook = func(context.Context, apix.Activity) {} })).
			server.Mount(unitOf(route("GET", "/v1/conversations", policy, fencedHandler(&saw))))
		var mountErr *apix.MountError
		if !errors.As(err, &mountErr) || !strings.Contains(err.Error(), "admission-only deletion fence") {
			t.Errorf("%s: listed route mounted: %v", name, err)
		}
	}
}

// Only a listed route's call, after the gate admitted its tenant, skips the store's marker read.
func TestAdmissionFencedOnlyOnListedRoutesAfterTheGate(t *testing.T) {
	t.Parallel()
	var listed, other bool
	b := newBench(t, unitOf(
		route("GET", "/v1/conversations", pureRead(), fencedHandler(&listed)),
		route("GET", "/v1/conversations/count", pureRead(), fencedHandler(&other)),
	))
	for path, saw := range map[string]*bool{"/v1/conversations": &listed, "/v1/conversations/count": &other} {
		if got := b.do(t, request{method: "GET", path: path, uid: testUID}); got.Code != http.StatusOK {
			t.Fatalf("%s: %d %s", path, got.Code, got.Body)
		}
		if want := path == "/v1/conversations"; *saw != want {
			t.Errorf("%s: AdmissionFenced %v, want %v", path, *saw, want)
		}
	}
	// A refused gate never reaches the handler, so no call is minted at all.
	b.gate.set(testUID, apix.Marker{Exists: true, Status: "running"})
	listed = false
	if got := b.do(t, request{method: "GET", path: "/v1/conversations", uid: testUID}); got.Code != http.StatusForbidden || listed {
		t.Fatalf("a deleting tenant was admitted: %d %s", got.Code, got.Body)
	}
}
