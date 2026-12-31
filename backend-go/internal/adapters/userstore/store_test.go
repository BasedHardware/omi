package userstore_test

import (
	"encoding/base64"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/userstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/users"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestLanguageAndProfileReadThroughShell(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	const uid = "uid-test-language"
	ref := bench.Raw.Doc("users/" + uid)
	if _, err := ref.Set(t.Context(), map[string]any{
		"name": "Sample Name", "store_recording_permission": false, "byok": map[string]any{"fingerprint": "sample"},
		"onboarding":                map[string]any{"completed": true},
		"transcription_preferences": map[string]any{"vocabulary": []string{"sample"}, "single_language_mode": true},
	}); err != nil {
		t.Fatal(err)
	}
	u := users.Unit(users.Ports{Store: userstore.New(bench.Store, nil, "", nil), Clock: clock.System{}})
	handler := apitest.Open(t, u, apitest.Deps{ActivityHook: apitest.IgnoreActivity, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
	for _, check := range []struct{ method, path, body, want string }{
		{"PATCH", "language", `{"language":"Japanese"}`, `"single_language_mode":true`},
		{"GET", "transcription-preferences", "", `"vocabulary":["sample"]`},
		{"GET", "profile", "", `"onboarding":{"completed":true}`},
		{"GET", "profile", "", `"language":"ja"`},
		{"GET", "profile", "", `"store_recording_permission":false`},
		{"GET", "transcription-preferences", "", `"single_language_mode":true`},
		{"PATCH", "language", `{"language":"multi"}`, `"single_language_mode":false`},
		{"GET", "transcription-preferences", "", `"single_language_mode":false`},
	} {
		req := httptest.NewRequestWithContext(t.Context(), check.method, "/v1/users/"+check.path, strings.NewReader(check.body))
		req.Header.Set("Authorization", apitest.Bearer(uid))
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, req)
		if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), check.want) || strings.Contains(rec.Body.String(), `"byok"`) {
			t.Fatalf("%s %s: %d %s", check.method, check.path, rec.Code, rec.Body.String())
		}
	}
}

// Python's account_cloud_sync_setting: only an absent field or a stored true is enabled.
func TestPrivateCloudSyncIsOnOnlyWhenAbsentOrTrue(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	u := users.Unit(users.Ports{Store: userstore.New(bench.Store, nil, "", nil), Clock: clock.System{}})
	handler := apitest.Open(t, u, apitest.Deps{ActivityHook: apitest.IgnoreActivity, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
	for name, check := range map[string]struct {
		stored map[string]any
		want   string
	}{
		"absent": {map[string]any{"name": "Sample Name"}, "true"},
		"true":   {map[string]any{"private_cloud_sync_enabled": true}, "true"},
		"false":  {map[string]any{"private_cloud_sync_enabled": false}, "false"},
		"null":   {map[string]any{"private_cloud_sync_enabled": nil}, "false"},
		"string": {map[string]any{"private_cloud_sync_enabled": "true"}, "false"},
	} {
		uid := "uid-test-sync-" + name
		if _, err := bench.Raw.Doc("users/"+uid).Set(t.Context(), check.stored); err != nil {
			t.Fatal(err)
		}
		req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/users/private-cloud-sync", http.NoBody)
		req.Header.Set("Authorization", apitest.Bearer(uid))
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, req)
		if want := `"private_cloud_sync_enabled":` + check.want; rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), want) {
			t.Errorf("%s: %d %s, want %s", name, rec.Code, rec.Body.String(), want)
		}
	}
}

func TestDeletingOwnerCannotWrite(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	const uid = "uid-test-deleting"
	bench.Mark(t, uid, map[string]any{"wipe_status": "pending_deletion"})
	s := userstore.New(bench.Store, nil, "", nil)
	complete := true
	err := s.Write(t.Context(), apitest.CallForTest(t, uid), users.Patch{Onboarding: &users.Onboarding{Completed: &complete}})
	if !errors.Is(err, docstore.ErrOwnerDeleting) || bench.Exists(t, "users/"+uid) {
		t.Fatalf("expected refused write, got %v", err)
	}
}

func TestTranscriptionPreferencesUpdateEvictsCachedOwnerProjection(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	cache := redistest.Open(t, os.Getenv)
	uid := redistest.Unique(t, "uid-test-preferences-")
	const cached = `{"single_language_mode":true}`
	const version = "users-test"
	key := func(owner string) string {
		return "fs:v" + version + ":user_transcription_prefs:v1:b64:" + base64.RawURLEncoding.EncodeToString([]byte(owner))
	}
	ownerKey, otherKey := key(uid), key(uid+"-other")
	for _, name := range []string{ownerKey, otherKey} {
		if err := cache.SetEX(t.Context(), name, cached, time.Minute); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := bench.Raw.Doc("users/"+uid).Set(t.Context(), map[string]any{
		"transcription_preferences": map[string]any{"single_language_mode": true},
	}); err != nil {
		t.Fatal(err)
	}
	store := userstore.New(bench.Store, cache, version, nil)
	call := apitest.CallForTest(t, uid)
	single := false
	if err := store.Write(t.Context(), call, users.Patch{Single: &single}); err != nil {
		t.Fatal(err)
	}
	got, err := store.Read(t.Context(), call)
	if err != nil || got.Preferences.Single {
		t.Fatalf("updated single-language mode = %t, err = %v", got.Preferences.Single, err)
	}
	if _, ok, err := cache.Get(t.Context(), ownerKey); err != nil || ok {
		t.Fatalf("owner cache present = %t, err = %v", ok, err)
	}
	if value, ok, err := cache.Get(t.Context(), otherKey); err != nil || !ok || value != cached {
		t.Fatalf("other owner cache = %q, present = %t, err = %v", value, ok, err)
	}
}

func TestRevocationRemainsAuthoritativeWhenRedisCleanupIsLost(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	cache := redistest.Open(t, os.Getenv)
	uid := redistest.Unique(t, "uid-test-consent-")
	key := "users:" + uid + ":geolocation"
	if err := cache.SetEX(t.Context(), key, `{"latitude":0,"longitude":0}`, time.Minute); err != nil {
		t.Fatal(err)
	}
	now := time.Unix(1000, 0)
	call := apitest.CallForTest(t, uid)
	value := users.Consent{Status: "revoked", Purpose: "chat_city_context", GrantedAt: now, ExpiresAt: now, RevokedAt: &now}
	withoutRedis := userstore.New(bench.Store, nil, "", nil)
	if err := withoutRedis.Write(t.Context(), call, users.Patch{Consent: &value}); err != nil {
		t.Fatal(err)
	}
	state, err := withoutRedis.Read(t.Context(), call)
	if err != nil || state.Consent.Status != "revoked" {
		t.Fatalf("consent %q (%v)", state.Consent.Status, err)
	}
	if _, ok, err := cache.Get(t.Context(), key); err != nil || !ok {
		t.Fatalf("expected retained cache entry (%v)", err)
	}
	withRedis := userstore.New(bench.Store, cache, "", nil)
	if err := withRedis.Write(t.Context(), call, users.Patch{Consent: &value}); err != nil {
		t.Fatal(err)
	}
	if _, ok, err := cache.Get(t.Context(), key); err != nil || ok {
		t.Fatalf("expected cleaned cache entry (%v)", err)
	}
}

func TestLegacySettingsThroughShell(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	const uid = "uid-test-legacy-settings"
	u := users.Unit(users.Ports{Store: userstore.New(bench.Store, nil, "", nil), Clock: clock.System{}})
	handler := apitest.Open(t, u, apitest.Deps{ActivityHook: apitest.IgnoreActivity, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
	for _, tc := range []struct {
		fields     map[string]any
		path, want string
	}{
		{map[string]any{"training_data_opt_in": map[string]any{"timestamp": "legacy"}}, "training-data-opt-in", `"opted_in":true`},
		{map[string]any{"training_data_opt_in": map[string]any{}}, "training-data-opt-in", `"opted_in":false`},
		{map[string]any{"location_context_consent": "invalid"}, "location-context-consent", `"enabled":false`},
		{map[string]any{"location_context_consent": "invalid", "language": "en"}, "language", `"language":"en"`},
	} {
		if _, err := bench.Raw.Doc("users/"+uid).Set(t.Context(), tc.fields); err != nil {
			t.Fatal(err)
		}
		req := httptest.NewRequestWithContext(t.Context(), "GET", "/v1/users/"+tc.path, nil)
		req.Header.Set("Authorization", apitest.Bearer(uid))
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, req)
		if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), tc.want) {
			t.Errorf("%s: %d %s, want %s", tc.path, rec.Code, rec.Body.String(), tc.want)
		}
	}
}

func TestConsentGrantAndRevokeThroughShell(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	const uid = "uid-test-consent-roundtrip"
	u := users.Unit(users.Ports{Store: userstore.New(bench.Store, nil, "", nil), Clock: clock.System{}})
	handler := apitest.Open(t, u, apitest.Deps{ActivityHook: apitest.IgnoreActivity, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
	for _, tc := range []struct{ method, body, want string }{
		{"PUT", `{"enabled":true,"disclosure_accepted":true}`, `"enabled":true`},
		{"GET", "", `"enabled":true`},
		{"PUT", `{"enabled":false}`, `"enabled":false`},
		{"GET", "", `"enabled":false`},
	} {
		req := httptest.NewRequestWithContext(t.Context(), tc.method, "/v1/users/location-context-consent", strings.NewReader(tc.body))
		req.Header.Set("Authorization", apitest.Bearer(uid))
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, req)
		if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), tc.want) {
			t.Fatalf("%s: %d %s, want %s", tc.method, rec.Code, rec.Body.String(), tc.want)
		}
	}
}

func TestTenantReadsRespectDeletion(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	const uid = "uid-test-deleting"
	b.Mark(t, uid, map[string]any{"wipe_status": "deleting"})
	store := userstore.New(b.Store, nil, "", nil)
	call := apitest.CallForTest(t, uid)
	_, profile := store.ReadProfile(t.Context(), call)
	_, settings := store.Read(t.Context(), call)
	_, assistant := store.Assistant(t.Context(), call, nil)
	for _, err := range []error{profile, settings, assistant} {
		if !errors.Is(err, docstore.ErrOwnerDeleting) {
			t.Fatalf("expected deletion fence, got %v", err)
		}
	}
}
