package main

import (
	"crypto/rand"
	"os"
	"testing"

	"cloud.google.com/go/firestore"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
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
	user := "apid-hook-" + rand.Text()
	activity := apix.Activity{Tenant: user, Method: "PATCH", Pattern: "/v1/users/onboarding",
		AppPlatform: "macOS", DeviceIDHash: "0123ABCD", AppVersion: " 1.2.3 "}
	hook(t.Context(), activity)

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
	if _, err = bench.Raw.Collection("users").Doc(user).Update(t.Context(), []firestore.Update{{Path: "last_active_os", Value: "held"}}); err != nil {
		t.Fatal(err)
	}
	hook(t.Context(), activity)
	if again, getErr := bench.Raw.Collection("users").Doc(user).Get(t.Context()); getErr != nil || again.Data()["last_active_os"] != "held" {
		t.Fatalf("throttled request wrote: %v %v", getErr, again.Data())
	}

	// A deleting account is fenced: nothing is created.
	deleting := "apid-hook-" + rand.Text()
	bench.Mark(t, deleting, map[string]any{"wipe_status": "pending_deletion"})
	activity.Tenant = deleting
	hook(t.Context(), activity)
	if _, err = bench.Raw.Collection("users").Doc(deleting).Get(t.Context()); err == nil {
		t.Fatal("fenced account gained a user document")
	}
}
