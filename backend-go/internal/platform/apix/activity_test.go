package apix_test

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"sync/atomic"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func withActivity(h apix.ActivityHook) benchOption {
	return withConfig(func(c *apix.Config) { c.ActivityHook = h })
}

func TestActivityMountRequiresExplicitSafePolicy(t *testing.T) {
	t.Parallel()
	p := userPolicy()
	p.Effect = apix.EffectPureRead
	p.AuthActivity = apix.AuthWithActivityHooks
	u := unitOf(route("GET", "/activity", p, echo))
	if newServer(t).server.Mount(u) == nil {
		t.Fatal("mounted without a hook")
	}
	b := newServer(t, withActivity(func(context.Context, apix.Activity) {}))
	for name, policy := range map[string]apix.Policy{"unknown": p, "open": p, "public": publicPolicy(), "service": publicPolicy()} {
		policy.AuthActivity = apix.AuthWithActivityHooks
		switch name {
		case "unknown":
			policy.AuthActivity = 255
		case "open":
			policy.Deletion, policy.DataDomain = apix.GateOpen, apix.DomainAuth
		case "service":
			policy.Auth = []apix.AuthClass{apix.AuthAdminKey}
		}
		bad := unitOf(route("GET", "/bad", policy, echo))
		if b.server.Mount(bad) == nil || b.server.MountReadOnly(bad, nil) == nil {
			t.Fatalf("mounted %s activity policy", name)
		}
	}
	if err := b.server.Mount(u); err != nil {
		t.Fatal(err)
	}
}

func TestActivityCannotBeApprovedAsCache(t *testing.T) {
	t.Parallel()
	for _, effect := range []apix.Effect{apix.EffectPureRead, apix.EffectReadWithCache} {
		b := newServer(t, withActivity(func(context.Context, apix.Activity) {}))
		p := userPolicy()
		p.Effect = apix.EffectPureRead
		read := route("GET", "/read", p, echo)
		p.AuthActivity, p.Effect = apix.AuthWithActivityHooks, effect
		u := unitOf(read, route("GET", "/write", p, echo))
		if b.server.MountReadOnly(u, func(string, string) bool { return true }) == nil {
			t.Fatal("approved activity")
		}
		if err := b.server.Mount(u); err != nil {
			t.Fatal(err)
		}
	}
}

func TestActivityAfterAdmissionBeforeHandler(t *testing.T) {
	t.Parallel()
	var calls atomic.Int32
	want := apix.Activity{Tenant: testUID, Method: "GET", Pattern: "/things/{id}", AppPlatform: "ios", DeviceIDHash: "12345678", AppVersion: "1.2"}
	hook := func(ctx context.Context, a apix.Activity) {
		if _, ok := ctx.Deadline(); !ok || a != want {
			t.Errorf("unexpected hook input %+v", a)
		}
		calls.Add(1)
	}
	b := newServer(t, withActivity(hook))
	p := userPolicy()
	p.Effect = apix.EffectPureRead
	if err := b.server.MountReadOnly(unitOf(route("GET", "/read", p, echo)), nil); err != nil {
		t.Fatal(err)
	}
	req := request{method: "GET", path: "/read", uid: testUID, headers: map[string]string{"X-App-Platform": "ios", "X-Device-Id-Hash": "12345678", "X-App-Version": "1.2"}}
	if got := b.do(t, req); got.Code != http.StatusOK || calls.Load() != 0 || b.gate.reads != 1 {
		t.Fatal("read-only admission changed")
	}
	p.AuthActivity = apix.AuthWithActivityHooks
	u := unitOf(route("GET", want.Pattern, p, func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		if calls.Load() != 1 || in.Header("X-App-Platform") != "" {
			t.Error("wrong hook order or leaked header")
		}
		return echo(ctx, c, in)
	}))
	u.Name = "active"
	if err := b.server.Mount(u); err != nil {
		t.Fatal(err)
	}
	p.Auth[0] = apix.AuthNone
	req.path = "/things/7"
	if got := b.do(t, req); got.Code != http.StatusOK || calls.Load() != 1 {
		t.Fatalf("got %d, calls %d", got.Code, calls.Load())
	}
}

func TestActivitySkippedOnRefusal(t *testing.T) {
	t.Parallel()
	fence := testFence(func(string, string, apix.Policy) (apix.Admit, error) {
		return func(_ context.Context, p apix.Principal, in apix.Input) (apix.Principal, *apix.Error) {
			if in.Header("X-Deny") != "" {
				return p, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "denied"}
			}
			return p, nil
		}, nil
	})
	p := limitedPolicy(apix.OutageRefuse)
	p.AuthActivity = apix.AuthWithActivityHooks
	b := newBench(t, unitOf(route("GET", "/read", p, echo)), withFences(fence), withActivity(func(context.Context, apix.Activity) { t.Error("hook ran") }))
	req := request{method: "GET", path: "/read"}
	check := func(status int) {
		t.Helper()
		if got := b.do(t, req); got.Code != status {
			t.Fatalf("got %d want %d", got.Code, status)
		}
	}
	check(401)
	req.uid = testUID
	b.gate.err = errors.New("unavailable")
	check(503)
	b.gate.err = nil
	b.gate.set(testUID, apix.Marker{Exists: true, Status: "pending_deletion"})
	check(403)
	b.gate.set(testUID, apix.Marker{})
	req.headers = map[string]string{"X-Deny": "true"}
	check(403)
	req.headers = nil
	b.limiter.err = errors.New("offline")
	check(503)
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	b.limiter.err = nil
	b.doContext(t, ctx, req)
}

func TestConcurrentActivityIsRequestScoped(t *testing.T) {
	t.Parallel()
	p := userPolicy()
	active := p
	active.AuthActivity = apix.AuthWithActivityHooks
	var calls atomic.Int32
	b := newBench(t, unitOf(route("GET", "/read", p, echo), route("GET", "/active", active, echo)),
		withActivity(func(_ context.Context, a apix.Activity) {
			if a.Pattern != "/active" || a.AppVersion != "version-"+a.Tenant {
				t.Error("activity crossed request boundaries")
			}
			calls.Add(1)
		}))
	const n = 32
	t.Cleanup(func() {
		if calls.Load() != n {
			t.Fatalf("got %d calls, want %d", calls.Load(), n)
		}
	})
	for i := range n {
		uid := fmt.Sprintf("user-%d", i)
		t.Run(uid, func(t *testing.T) {
			t.Parallel()
			for _, path := range []string{"/read", "/active"} {
				req := request{method: "GET", path: path, uid: uid, headers: map[string]string{"X-App-Version": "version-" + uid}}
				if got := b.do(t, req); got.Code != http.StatusOK {
					t.Fatalf("got %d", got.Code)
				}
			}
		})
	}
}

// A read-only route Python records on (Config.RecordsActivity) runs the hook after the
// deletion gate and fences and before the rate limit, as get_current_user_uid records before
// with_rate_limit counts: a 429 has recorded. Other read-only routes, refused requests and
// public routes record nothing.
func TestReadOnlyRecordsActivityBeforeTheLimit(t *testing.T) {
	t.Parallel()
	var calls atomic.Int32
	records := func(_, pattern string) bool { return pattern == "/recorded" || pattern == "/public" }
	b := newServer(t, withActivity(func(_ context.Context, a apix.Activity) {
		if a.Tenant != testUID || a.Pattern != "/recorded" || a.AppPlatform != "macos" {
			t.Errorf("unexpected hook input %+v", a)
		}
		calls.Add(1)
	}), withConfig(func(c *apix.Config) { c.RecordsActivity = records }))
	limited := limitedPolicy(apix.OutageRefuse)
	limited.Effect = apix.EffectPureRead
	plain := userPolicy()
	plain.Effect = apix.EffectPureRead
	public := publicPolicy()
	public.Effect = apix.EffectPureRead
	u := unitOf(route("GET", "/recorded", limited, func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		if calls.Load() == 0 {
			t.Error("handler ran before the hook")
		}
		return echo(ctx, c, in)
	}), route("GET", "/plain", plain, echo), route("GET", "/public", public, echo))
	if err := b.server.MountReadOnly(u, nil); err != nil {
		t.Fatal(err)
	}
	req := request{method: "GET", path: "/recorded", uid: testUID, headers: map[string]string{"X-App-Platform": "macos"}}
	check := func(r request, status int, want int32) {
		t.Helper()
		if got := b.do(t, r); got.Code != status || calls.Load() != want {
			t.Fatalf("%s: got %d with %d hook calls, want %d with %d", r.path, got.Code, calls.Load(), status, want)
		}
	}
	check(request{method: "GET", path: "/plain", uid: testUID}, http.StatusOK, 0)
	check(request{method: "GET", path: "/public"}, http.StatusOK, 0)
	check(request{method: "GET", path: "/recorded"}, http.StatusUnauthorized, 0)
	b.gate.set(testUID, apix.Marker{Exists: true, Status: "pending_deletion"})
	check(req, http.StatusForbidden, 0)
	b.gate.set(testUID, apix.Marker{})
	for i := range int32(5) {
		check(req, http.StatusOK, i+1)
	}
	check(req, http.StatusTooManyRequests, 6)
	b.limiter.err = errors.New("offline")
	check(req, http.StatusServiceUnavailable, 7)
}

// Without the hook, or with no predicate, a read-only route records nothing.
func TestReadOnlyRecordsActivityNeedsHookAndPredicate(t *testing.T) {
	t.Parallel()
	p := userPolicy()
	p.Effect = apix.EffectPureRead
	for _, option := range []benchOption{
		withConfig(func(c *apix.Config) { c.RecordsActivity = func(string, string) bool { return true } }),
		withActivity(func(context.Context, apix.Activity) { t.Error("hook ran") }),
	} {
		b := newServer(t, option)
		if err := b.server.MountReadOnly(unitOf(route("GET", "/read", p, echo)), nil); err != nil {
			t.Fatal(err)
		}
		if got := b.do(t, request{method: "GET", path: "/read", uid: testUID}); got.Code != http.StatusOK {
			t.Fatalf("got %d", got.Code)
		}
	}
}
