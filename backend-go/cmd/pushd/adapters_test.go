package main

import (
	"maps"
	"os"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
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
	for _, extra := range []map[string]string{{"PUSHD_SETTINGS": "fixed"}, {}} {
		extra["PUSHD_MODE"] = "serve"
		if _, err := readConfig(liveEnv(extra)); err == nil || !strings.Contains(err.Error(), "PUSHD_DEV_WEBHOOKS=live") {
			t.Fatalf("serve without every live adapter: %v", err)
		}
	}
	if _, err := readConfig(liveEnv(map[string]string{"PUSHD_MODE": "serve", "PUSHD_DEV_WEBHOOKS": "live"})); err == nil ||
		!strings.Contains(err.Error(), "PUSHD_CUSTODY=live") {
		t.Fatalf("serve without live custody: %v", err)
	}
	_, err := readConfig(liveEnv(custodyEnv(map[string]string{"PUSHD_MODE": "serve", "PUSHD_DEV_WEBHOOKS": "live"})))
	if err == nil {
		t.Fatal("serve started with unported adapters")
	}
	for _, port := range unported() {
		if !strings.Contains(err.Error(), port) {
			t.Errorf("refusal does not name %q: %v", port, err)
		}
	}
}

// custodyEnv adds what PUSHD_CUSTODY=live needs.
func custodyEnv(extra map[string]string) map[string]string {
	values := map[string]string{
		"PUSHD_CUSTODY": "live", "BUCKET_PRIVATE_CLOUD_SYNC": "private",
		"ENCRYPTION_SECRET": "0123456789abcdef0123456789abcdef",
	}
	maps.Copy(values, extra)
	return values
}

func TestLiveCustodyNeedsServeLiveSettingsABucketAndAKey(t *testing.T) {
	t.Parallel()
	if cfg, err := readConfig(env(nil)); err != nil || cfg.adapters.custody != adapterOff {
		t.Fatalf("custody must default off: %+v, %v", cfg.adapters, err)
	}
	// serve itself stays refused while ports are unported, so only the custody checks that
	// run before that refusal can be told apart here.
	for name, extra := range map[string]map[string]string{
		"custody in shadow mode":    {},
		"custody on fixed settings": {"PUSHD_MODE": "serve", "PUSHD_SETTINGS": "fixed"},
		"no bucket":                 {"PUSHD_MODE": "serve", "BUCKET_PRIVATE_CLOUD_SYNC": ""},
		"short key":                 {"PUSHD_MODE": "serve", "ENCRYPTION_SECRET": "short"},
		"unknown custody":           {"PUSHD_CUSTODY": "on"},
	} {
		_, err := readConfig(liveEnv(custodyEnv(extra)))
		if err == nil || strings.Contains(err.Error(), "production adapter for") {
			t.Errorf("%s: %v", name, err)
		}
	}
	var a adapterConfig
	if err := a.readCustody(env(custodyEnv(nil))); err != nil || a.privateBucket != "private" {
		t.Fatalf("custody config = %+v, %v", a, err)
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
		"webhooks in shadow mode":  {"PUSHD_DEV_WEBHOOKS": "live"},
		"unknown webhook mode":     {"PUSHD_DEV_WEBHOOKS": "on"},
	} {
		if _, err := readConfig(liveEnv(extra)); err == nil {
			t.Errorf("%s: accepted", name)
		}
	}
}

// The binary wires the live settings source to Python's Redis keys and Firestore document,
// and the developer webhooks to both of their ports, and measures each call.
func TestLiveAdaptersAreWiredAndMeasured(t *testing.T) {
	t.Parallel()
	redisCfg := redistest.Config(t, os.Getenv)
	redis := redistest.Open(t, os.Getenv)
	bench := docstoretest.Open(t)
	project := strings.SplitN(bench.Raw.Collection("users").Path, "/", 3)[1]
	uid := redistest.Unique(t, "u")
	for key, value := range map[string]string{
		"users:" + uid + ":developer:webhook_status:audio_bytes": "true",
		"users:" + uid + ":developer:webhook:audio_bytes":        "http://127.0.0.1:9/hook,2",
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
	// Config refuses live webhooks outside serve, and serve is refused; select them directly.
	cfg.adapters.devWebhooks = adapterLive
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
	if err := s.transcripts[sinkTranscriptWebhook].Transcript(t.Context(), uid, "ios", pushd.TranscriptItem{}); err != nil {
		t.Fatal(err)
	}
	if err := s.audio[pushd.AudioWebhook].Audio(t.Context(), uid, pushd.AudioItem{SampleRate: 8000, Data: []byte{1, 2}}); err != nil {
		t.Fatal(err)
	}
	if value(m.webhookDeliveries.WithLabelValues("realtime_transcript", "not_configured")) != 1 ||
		value(m.webhookAttempts.WithLabelValues("audio_bytes", "unsafe")) != 1 ||
		value(m.webhookDeliveries.WithLabelValues("audio_bytes", "rejected")) != 1 {
		t.Fatal("developer webhooks were not wired to their ports")
	}
}
