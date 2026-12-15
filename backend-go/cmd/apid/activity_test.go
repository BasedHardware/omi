package main

import (
	"context"
	"crypto/rand"
	"os"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/privacywindow"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/writeacct"
)

// The route-scoped hook records Python's platform and device activity once per throttle
// window, under the deletion fence, and is absent without Redis.
func TestRouteScopedActivityHook(t *testing.T) {
	bench := docstoretest.Open(t)
	redis := redistest.Open(t, os.Getenv)
	if (&batch{docs: bench.Store}).activityHook(ModeRoutes) != nil || (&batch{docs: bench.Store, redis: redis}).activityHook(ModeReadOnly) != nil {
		t.Fatal("hook without Redis or outside route-scoped serving")
	}
	hook := (&batch{docs: bench.Store, redis: redis, metrics: prometheus.NewRegistry()}).activityHook(ModeRoutes)
	reg := prometheus.NewRegistry()
	meter, err := writeacct.New(reg, writeEffects(w1Routes(t)))
	if err != nil {
		t.Fatal(err)
	}
	b := w1Bench{t: t, reg: reg, meter: meter, window: privacywindow.New(redis, clock.System{}, "demo-apid", "")}
	bench.Store.OnPrivacyCommits(b.window.Invalidate)
	const route = "PATCH /v1/users/onboarding"
	user := "apid-hook-" + rand.Text()
	activity := apix.Activity{Tenant: user, Method: "PATCH", Pattern: "/v1/users/onboarding",
		AppPlatform: "macOS", DeviceIDHash: "0123ABCD", AppVersion: " 1.2.3 "}
	b.request(route, 200, func(ctx context.Context) { hook(ctx, activity) })

	userDoc, err := bench.Raw.Collection("users").Doc(user).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if got := userDoc.Data(); got["last_active_platform"] != "desktop" || got["last_active_os"] != "macos" || got["signup_platform"] != "desktop" {
		t.Fatalf("user activity %v", got)
	}
	device, err := bench.Raw.Collection("users").Doc(user).Collection("client_devices").Doc("macos_0123abcd").Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if got := device.Data(); got["platform"] != "macos" || got["device_class"] != "desktop" || got["app_version"] != "1.2.3" {
		t.Fatalf("device activity %v", got)
	}

	// Inside the throttle window a second request writes nothing.
	b.request(route, 200, func(ctx context.Context) { hook(ctx, activity) })
	if again, getErr := bench.Raw.Collection("users").Doc(user).Get(t.Context()); getErr != nil || !again.UpdateTime.Equal(userDoc.UpdateTime) {
		t.Fatalf("throttled request wrote: %v", getErr)
	}

	// A deleting account is fenced: nothing is created.
	deleting := "apid-hook-" + rand.Text()
	bench.Mark(t, deleting, map[string]any{"wipe_status": "pending_deletion"})
	activity.Tenant = deleting
	b.request(route, 200, func(ctx context.Context) { hook(ctx, activity) })
	if _, err = bench.Raw.Collection("users").Doc(deleting).Get(t.Context()); err == nil {
		t.Fatal("fenced account gained a user document")
	}
	// Creating users/{uid} rotated its batch privacy token; the device document did not.
	b.want(route,
		wantCount{writeacct.ActivityUser, writeacct.Committed, 1},
		wantCount{writeacct.ActivityUser, writeacct.SkippedThrottle, 1},
		wantCount{writeacct.ActivityUser, writeacct.Fenced, 1},
		wantCount{writeacct.ActivityDevice, writeacct.Committed, 1},
		wantCount{writeacct.ActivityDevice, writeacct.SkippedThrottle, 1},
		wantCount{writeacct.ActivityDevice, writeacct.Fenced, 1},
		wantCount{writeacct.PrivacyToken, writeacct.Committed, 1},
		wantCount{writeacct.PrivacyWindow, writeacct.Committed, 1},
	)
}
