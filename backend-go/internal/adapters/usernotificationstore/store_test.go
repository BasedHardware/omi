package usernotificationstore_test

import (
	"errors"
	"net/http"
	"net/http/httptest"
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

func TestRegistrationCommitOrder(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	store := usernotificationstore.New(bench.Store)
	ctx := t.Context()
	for _, ordered := range []bool{true, false} {
		owner := "uid-test-unversioned"
		r := usernotifications.Registration{Token: "new", Device: "ios_test", Zone: "UTC"}
		if ordered {
			owner = "uid-test-ordered"
			r.Order = new(int64(2))
		}
		profile := bench.Raw.Doc("users/" + owner)
		if _, err := profile.Set(ctx, map[string]any{"fcm_token": "old", "time_zone": "Europe/Paris"}); err != nil {
			t.Fatal(err)
		}
		if ok, err := store.Register(ctx, apitest.CallForTest(t, owner), r); err != nil || !ok {
			t.Fatalf("registration: %v %v", ok, err)
		}
		device, err := profile.Collection("fcm_tokens").Doc(r.Device).Get(ctx)
		if err != nil {
			t.Fatal(err)
		}
		fallback, err := profile.Collection("fcm_tokens").Doc("unknown_default").Get(ctx)
		if err != nil {
			t.Fatal(err)
		}
		after, err := profile.Get(ctx)
		if err != nil {
			t.Fatal(err)
		}
		if ordered {
			if !device.UpdateTime.Before(fallback.UpdateTime) || fallback.Data()["time_zone"] != "UTC" {
				t.Error("ordered token must commit before migration")
			}
		} else if !fallback.UpdateTime.Before(device.UpdateTime) || fallback.Data()["time_zone"] != "Europe/Paris" {
			t.Error("unversioned token must commit after migration")
		}
		if !device.UpdateTime.Before(after.UpdateTime) || !fallback.UpdateTime.Before(after.UpdateTime) {
			t.Error("last owner write must follow both token commits")
		}
	}
}
