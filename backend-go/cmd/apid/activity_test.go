package main

import (
	"context"
	"crypto/rand"
	"encoding/json"
	"os"
	"slices"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/privacywindow"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/writeacct"
)

// The route-scoped hook records Python's platform and device activity once per throttle
// window, under the deletion fence, and is absent without Redis.
func TestRouteScopedActivityHook(t *testing.T) {
	bench := docstoretest.Open(t)
	redis := redistest.Open(t, os.Getenv)
	if (&batch{docs: bench.Store}).activityHook(ModeRoutes, false) != nil || (&batch{docs: bench.Store, redis: redis}).activityHook(ModeReadOnly, false) != nil {
		t.Fatal("hook without Redis or outside route-scoped serving")
	}
	hook := (&batch{docs: bench.Store, redis: redis, metrics: prometheus.NewRegistry()}).activityHook(ModeRoutes, false)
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

// The read-only switch: off unless APID_READONLY_ACTIVITY is exactly "on" outside full mode,
// refused without Redis, and on it names exactly the routes python_activity.json marks.
func TestReadOnlyRecordingSwitch(t *testing.T) {
	bench := docstoretest.Open(t)
	redis := redistest.Open(t, os.Getenv)
	b := &batch{docs: bench.Store, redis: redis}
	for _, tc := range []struct {
		mode  SelectionMode
		value string
	}{{ModeReadOnly, ""}, {ModeReadOnly, "true"}, {ModeReadOnly, "ON"}, {ModeFull, "on"}} {
		if readOnlyRecordingOn(tc.mode, func(string) string { return tc.value }) {
			t.Fatalf("%v %q: recording", tc.mode, tc.value)
		}
	}
	for _, mode := range []SelectionMode{ModeReadOnly, ModeRoutes} {
		if !readOnlyRecordingOn(mode, func(string) string { return "on" }) {
			t.Fatalf("%v: not recording", mode)
		}
	}
	if _, err := (&batch{docs: bench.Store}).readOnlyRecording(); err == nil {
		t.Fatal("recording without Redis")
	}
	records, err := b.readOnlyRecording()
	if err != nil || records == nil {
		t.Fatal(err)
	}
	// get_current_user_uid records on the chat-message count; /v1/trends is public.
	if !records("GET", "/v1/users/stats/chat-messages") || records("GET", "/v1/trends") || records("GET", "/{$}") {
		t.Fatal("recording routes differ from python_activity.json")
	}
	if b.activityHook(ModeReadOnly, true) == nil || b.activityHook(ModeReadOnly, false) != nil {
		t.Fatal("the read-only hook follows the switch")
	}
	selected, err := registeredUnits().resolve(ModeReadOnly, []string{"chat-sessions", "insights"})
	if err != nil {
		t.Fatal(err)
	}
	effects := writeEffects(nil)
	recordingEffects(effects, selected, records)
	if len(effects["GET /v1/users/stats/chat-messages"]) != 4 || effects["POST /v2/chat-sessions"] != nil {
		t.Fatalf("metered routes %v", effects)
	}
	recordingEffects(effects, selected, nil)
}

// python_activity.json names every route apid declares, in routes.jsonl's order; rerun
// scripts/parity/python_activity.py after the inventory changes.
func TestPythonActivityCoversInventory(t *testing.T) {
	routes, err := os.ReadFile(routesFile)
	if err != nil {
		t.Fatal(err)
	}
	var want, got []string
	for line := range strings.Lines(string(routes)) {
		var row manifestRoute
		if err = json.Unmarshal([]byte(line), &row); err != nil {
			t.Fatal(err)
		}
		want = append(want, row.Method+" "+row.Path)
	}
	for line := range strings.Lines(string(pythonActivity)) {
		var row pythonActivityRow
		if err = json.Unmarshal([]byte(line), &row); err != nil {
			t.Fatal(err)
		}
		got = append(got, row.Method+" "+row.Path)
	}
	if !slices.Equal(got, want) {
		t.Fatal("python_activity.json differs from routes.jsonl: rerun scripts/parity/python_activity.py")
	}
}

// A failed activity write leaves the request alone, as Python's try/except around
// record_user_platform and record_client_device does: the hook returns, the failure is
// counted, and the request ends with the handler's status.
func TestReadOnlyActivityWriteFailureKeepsTheRequest(t *testing.T) {
	docstoretest.Open(t) // requires the emulator
	redis := redistest.Open(t, os.Getenv)
	broken, err := docstore.Open(t.Context(), docstore.Config{Project: "demo-apid-broken", Emulator: os.Getenv("FIRESTORE_EMULATOR_HOST")})
	if err != nil {
		t.Fatal(err)
	}
	if err = broken.Close(); err != nil {
		t.Fatal(err)
	}
	hook := (&batch{docs: broken, redis: redis}).activityHook(ModeReadOnly, true)
	const route = "GET /v1/users/stats/chat-messages"
	reg := prometheus.NewRegistry()
	effects := map[string][]writeacct.Effect{route: {writeacct.ActivityUser, writeacct.ActivityDevice, writeacct.PrivacyToken, writeacct.PrivacyWindow}}
	meter, err := writeacct.New(reg, effects)
	if err != nil {
		t.Fatal(err)
	}
	b := w1Bench{t: t, reg: reg, meter: meter}
	activity := apix.Activity{Tenant: "apid-hook-" + rand.Text(), Method: "GET", Pattern: "/v1/users/stats/chat-messages",
		AppPlatform: "ios", DeviceIDHash: "0123abcd"}
	b.request(route, 200, func(ctx context.Context) { hook(ctx, activity) })
	b.want(route,
		wantCount{writeacct.ActivityUser, writeacct.Error, 1},
		wantCount{writeacct.ActivityDevice, writeacct.Error, 1},
	)
	if got := b.count(route, writeacct.ActivityUser, writeacct.Committed); got != 0 {
		t.Fatalf("committed %v", got)
	}
}

func TestThePythonRecorderUsesTheShellsTestAdminKey(t *testing.T) {
	t.Parallel()
	source, err := os.ReadFile("../../parity/port_goldens/recording_setup.py")
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(source), "TEST_ADMIN_KEY = '"+apitest.TestAdminKey+"'") {
		t.Error("Python recorder and API test shell disagree on the test admin key")
	}
}
