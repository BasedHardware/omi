package main

import (
	"maps"
	"os"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func liveEnv(extra map[string]string) lookupEnv {
	values := map[string]string{
		"PUSHD_SETTINGS": "live", "REDIS_DB_HOST": "10.0.0.1", "FIRESTORE_PROJECT": "demo-project",
	}
	maps.Copy(values, extra)
	return env(values)
}

func TestServeIsRefusedUntilEveryPortHasAProductionAdapter(t *testing.T) {
	t.Parallel()
	if _, err := readConfig(env(map[string]string{"PUSHD_MODE": "serve"})); err == nil ||
		!strings.Contains(err.Error(), "PUSHD_SETTINGS=live") {
		t.Fatalf("serve with fixed settings: %v", err)
	}
	_, err := readConfig(liveEnv(map[string]string{"PUSHD_MODE": "serve"}))
	if err == nil {
		t.Fatal("serve started with unported adapters")
	}
	for _, port := range unported() {
		if !strings.Contains(err.Error(), port) {
			t.Errorf("refusal does not name %q: %v", port, err)
		}
	}
}

func TestLiveSettingsNeedTheirStoresAndRefuseAStrayProductionDatabase(t *testing.T) {
	t.Parallel()
	cfg, err := readConfig(liveEnv(map[string]string{"REDIS_DB_PORT": "6380", "REDIS_DB_PASSWORD": "pw"}))
	if err != nil || cfg.adapters.settings != adapterLive || cfg.adapters.redis.Addr != "10.0.0.1:6380" ||
		cfg.adapters.redis.Username != "default" || cfg.adapters.redis.Password != "pw" ||
		cfg.adapters.firestore.Project != "demo-project" || cfg.adapters.firestore.Database != "" {
		t.Fatalf("live config = %+v, %v", cfg.adapters, err)
	}
	cfg, err = readConfig(liveEnv(map[string]string{"FIRESTORE_PROJECT": "based-hardware", "FIRESTORE_DATABASE_ID": "omi-uc1"}))
	if err != nil || cfg.adapters.firestore.Database != "omi-uc1" {
		t.Fatalf("production database = %+v, %v", cfg.adapters.firestore, err)
	}
	for name, extra := range map[string]map[string]string{
		"no redis host":            {"REDIS_DB_HOST": ""},
		"bad redis port":           {"REDIS_DB_PORT": "70000"},
		"no project":               {"FIRESTORE_PROJECT": ""},
		"prod default database":    {"FIRESTORE_PROJECT": "based-hardware"},
		"named database elsewhere": {"FIRESTORE_DATABASE_ID": "omi-uc1"},
		"unknown selection":        {"PUSHD_SETTINGS": "cached"},
	} {
		if _, err := readConfig(liveEnv(extra)); err == nil {
			t.Errorf("%s: accepted", name)
		}
	}
}

// The binary wires the live settings source to Python's Redis keys and Firestore document,
// and measures each read.
func TestLiveSettingsAreWiredAndMeasured(t *testing.T) {
	t.Parallel()
	redisCfg := redistest.Config(t, os.Getenv)
	redis := redistest.Open(t, os.Getenv)
	bench := docstoretest.Open(t)
	project := strings.SplitN(bench.Raw.Collection("users").Path, "/", 3)[1]
	uid := redistest.Unique(t, "u")
	for key, value := range map[string]string{
		"users:" + uid + ":developer:webhook_status:audio_bytes": "true",
		"users:" + uid + ":developer:webhook:audio_bytes":        "https://example.test/hook,2",
	} {
		if _, err := redis.Do(t.Context(), "SET", key, value, "EX", "300"); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := bench.Raw.Doc("users/"+uid).Set(t.Context(), map[string]any{"private_cloud_sync_enabled": false}); err != nil {
		t.Fatal(err)
	}
	host, port, _ := strings.Cut(redisCfg.Addr, ":")
	cfg, err := readConfig(liveEnv(map[string]string{
		"REDIS_DB_HOST": host, "REDIS_DB_PORT": port, "REDIS_DB_PASSWORD": redisCfg.Password,
		"FIRESTORE_PROJECT": project, "FIRESTORE_EMULATOR_HOST": os.Getenv(docstoretest.HostEnv),
	}))
	if err != nil {
		t.Fatal(err)
	}
	m := newMetrics()
	s, closeSinks, err := openSinks(t.Context(), cfg, m)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if closeErr := closeSinks(); closeErr != nil {
			t.Error(closeErr)
		}
	}()
	got, err := s.settings.Settings(t.Context(), uid)
	if err != nil || got.WebhookSeconds == nil || *got.WebhookSeconds != 2 || got.AudioApps || got.PrivateCloudSync {
		t.Fatalf("settings = %+v, %v", got, err)
	}
	if value(m.settingsReads.WithLabelValues("ok")) != 1 || value(m.firestoreReads.WithLabelValues("lookup")) != 1 ||
		value(m.firestoreReads.WithLabelValues("count")) != 0 {
		t.Fatal("settings read was not measured")
	}
}
