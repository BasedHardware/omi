package usernotificationstore_test

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"sync"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/usernotificationstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/usernotifications"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const uid = "uid-test-notifications"

func TestRoutes(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	store := usernotificationstore.New(bench.Store)
	server := apitest.Open(t, usernotifications.Unit(store, store, nil), apitest.Deps{
		Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{},
	}).Handler()
	for _, check := range []struct {
		method, path, body, want string
		status                   int
	}{
		{http.MethodGet, "notification-settings", "", `{"enabled":true,"frequency":0}`, 200},
		{http.MethodGet, "mentor-notification-settings", "", `{"frequency":0}`, 200},
		{http.MethodGet, "daily-summary-settings", "", `{"enabled":true,"hour":22,"depth":"brief"}`, 200},
		{http.MethodPatch, "notification-settings", `{}`, `{"enabled":true,"frequency":0}`, 200},
		{http.MethodPatch, "notification-settings", `{"frequency":6}`, `"type":"less_than_equal"`, 422},
		{http.MethodPatch, "daily-summary-settings", `{"enabled":false,"hour":24}`, "Hour must be between 0 and 23", 400},
		{http.MethodPatch, "mentor-notification-settings", `{"frequency":-1}`, "Invalid frequency.", 400},
		{http.MethodPatch, "mentor-notification-settings", `{"frequency":4}`, `{"message":null,"status":"ok"}`, 200},
		{http.MethodGet, "mentor-notification-settings", "", `{"frequency":4}`, 200},
		{http.MethodPatch, "notification-settings", `{"enabled":false,"frequency":5}`, `{"enabled":false,"frequency":5}`, 200},
		{http.MethodPatch, "notification-settings", `{"frequency":0}`, `{"enabled":false,"frequency":0}`, 200},
		{http.MethodPatch, "daily-summary-settings", `{"enabled":false,"hour":0,"depth":"deep"}`, `{"depth":"deep","message":null,"status":"ok"}`, 200},
		{http.MethodPatch, "daily-summary-settings", `{}`, `{"depth":null,"message":null,"status":"ok"}`, 200},
		{http.MethodPut, "time-zone", `{"time_zone":"America/New_York"}`, `{"status":"Ok"}`, 200},
		{http.MethodPost, "fcm-token", `{"fcm_token":"fixture","time_zone":"UTC","registration_order":2}`, `{"status":"Ok"}`, 200},
		{http.MethodPost, "fcm-token", `{"fcm_token":"stale","time_zone":"UTC","registration_order":1}`, "superseded", 409},
		{http.MethodGet, "daily-summary-settings", "", `{"enabled":false,"hour":0,"depth":"deep"}`, 200},
		{http.MethodPost, "daily-summary-settings/test", `{}`, "", 404},
	} {
		req := httptest.NewRequestWithContext(t.Context(), check.method, "/v1/users/"+check.path, strings.NewReader(check.body))
		req.Header.Set("Authorization", apitest.Bearer(uid))
		req.Header.Set("X-App-Platform", "ios")
		req.Header.Set("X-Device-Id-Hash", "test")
		rec := httptest.NewRecorder()
		server.ServeHTTP(rec, req)
		if rec.Code != check.status || !strings.Contains(rec.Body.String(), check.want) {
			t.Fatalf("%s %s: %d %s", check.method, check.path, rec.Code, rec.Body.String())
		}
	}
	if !bench.Exists(t, "users/"+uid+"/fcm_tokens/ios_test") {
		t.Fatal("device headers did not select the token document")
	}
	rec := httptest.NewRecorder()
	server.ServeHTTP(rec, httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/users/notification-settings", nil))
	if rec.Code != http.StatusUnauthorized {
		t.Fatalf("unauthenticated response = %d", rec.Code)
	}
}

func TestLegacyMigrationAndOrderedReplay(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	store := usernotificationstore.New(bench.Store)
	call := apitest.CallForTest(t, uid)
	parent := bench.Raw.Doc("users/" + uid)
	if _, err := parent.Set(t.Context(), map[string]any{"fcm_token": "legacy", "time_zone": "Europe/Paris", "daily_summary_enabled": false, "daily_summary_hour_local": 0}); err != nil {
		t.Fatal(err)
	}
	order := int64(4)
	registration := usernotifications.Registration{Token: "new", Device: "ios_test", Zone: "UTC", Order: &order}
	if ok, err := store.Register(t.Context(), call, registration); err != nil || !ok {
		t.Fatalf("registration: %v %v", ok, err)
	}
	legacy, err := parent.Collection("fcm_tokens").Doc("unknown_default").Get(t.Context())
	if err != nil || legacy.Data()["token"] != "legacy" {
		t.Fatalf("legacy migration: %v", err)
	}
	token := parent.Collection("fcm_tokens").Doc("ios_test")
	before, err := token.Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if syncErr := store.SyncTimeZone(t.Context(), call, "Asia/Tokyo"); syncErr != nil {
		t.Fatal(syncErr)
	}
	if ok, retryErr := store.Register(t.Context(), call, registration); retryErr != nil || !ok {
		t.Fatalf("exact retry: %v %v", ok, retryErr)
	}
	after, err := token.Get(t.Context())
	if err != nil || !before.UpdateTime.Equal(after.UpdateTime) {
		t.Fatalf("exact retry rewrote device: %v", err)
	}
	owner, err := parent.Get(t.Context())
	if err != nil || owner.Data()["time_zone"] != "Asia/Tokyo" || owner.Data()["fcm_token"] != nil ||
		owner.Data()["daily_summary_enabled"] != false || owner.Data()["daily_summary_hour_local"] != int64(0) {
		t.Fatalf("migration or retry altered owner state: %v", err)
	}
	registration.Zone = "Europe/Paris"
	if ok, err := store.Register(t.Context(), call, registration); err != nil || ok {
		t.Fatalf("equal-order conflict: %v %v", ok, err)
	}
	if ok, err := store.Register(t.Context(), call, usernotifications.Registration{Token: "legacy", Device: "macos_test", Zone: "UTC"}); err != nil || !ok {
		t.Fatalf("unversioned registration: %v %v", ok, err)
	}
	if bench.Exists(t, "users/"+uid+"/fcm_tokens/unknown_default") {
		t.Fatal("duplicate fallback token still present")
	}
}

func TestConcurrentScheduleAndDeletionFence(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	store := usernotificationstore.New(bench.Store)
	call := apitest.CallForTest(t, uid)
	off := false
	midnight := 0
	var wg sync.WaitGroup
	wg.Go(func() {
		if err := store.UpdateSchedule(t.Context(), call, usernotifications.SchedulePatch{Enabled: &off, Hour: &midnight}); err != nil {
			t.Error(err)
		}
	})
	wg.Go(func() {
		if err := store.SyncTimeZone(t.Context(), call, "UTC"); err != nil {
			t.Error(err)
		}
	})
	wg.Wait()
	schedule, err := store.ReadSchedule(t.Context(), call)
	if err != nil || schedule.Enabled || schedule.Hour != 0 {
		t.Fatalf("concurrent timezone write lost explicit settings: %+v %v", schedule, err)
	}
	bench.Mark(t, uid, map[string]any{"wipe_status": "pending_deletion"})
	if _, err := store.Register(t.Context(), call, usernotifications.Registration{Token: "fixture", Device: "ios_test", Zone: "UTC"}); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("registration crossed deletion fence: %v", err)
	}
	if bench.Exists(t, "users/"+uid+"/fcm_tokens/ios_test") {
		t.Fatal("registration wrote a token for a deleting account")
	}
}

func TestSummaryWritesEachSuppliedSetting(t *testing.T) {
	var writes []string
	bench := docstoretest.OpenAccounted(t, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, _ int) {},
		Write:   func(collection, op, _ string) { writes = append(writes, collection+"/"+op) },
	})
	if _, err := bench.Raw.Doc("users/"+uid).Set(t.Context(), map[string]any{"daily_summary_enabled": true}); err != nil {
		t.Fatal(err)
	}
	store := usernotificationstore.New(bench.Store)
	call := apitest.CallForTest(t, uid)
	enabled, hour, depth := false, 0, "deep"
	for _, tc := range []struct {
		patch usernotifications.SchedulePatch
		want  []string
	}{
		{usernotifications.SchedulePatch{}, nil},
		{usernotifications.SchedulePatch{Enabled: &enabled, Hour: &hour}, []string{"users/update", "users/update"}},
		{usernotifications.SchedulePatch{Enabled: &enabled, Hour: &hour, Depth: &depth}, []string{"users/update", "users/update", "users/update"}},
	} {
		writes = nil
		if err := store.UpdateSchedule(t.Context(), call, tc.patch); err != nil || !slices.Equal(writes, tc.want) {
			t.Fatalf("schedule writes = %v, want %v, err = %v", writes, tc.want, err)
		}
	}
}
