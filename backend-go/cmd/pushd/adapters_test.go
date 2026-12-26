package main

import (
	"context"
	"encoding/json"
	"io"
	"maps"
	"math"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/webhookkeys"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

func liveEnv(extra map[string]string) lookupEnv {
	values := map[string]string{
		"PUSHD_SETTINGS": "live", "REDIS_DB_HOST": "10.0.0.1", "FIRESTORE_PROJECT": "demo-project",
	}
	maps.Copy(values, extra)
	return env(values)
}

func liveAppIntegrations() map[string]string {
	return map[string]string{
		"PUSHD_APP_INTEGRATIONS":                        "live",
		"PUSHD_APP_INTEGRATIONS_URL":                    "https://backend-sync.example/internal/pushd/realtime-integrations",
		"PUSHD_APP_INTEGRATIONS_AUDIENCE":               "https://backend-sync.example",
		"PUSHD_APP_INTEGRATIONS_AUTHORIZATION_APPROVED": "true",
		"PUSHD_APP_INTEGRATIONS_HEADROOM_APPROVED":      "true",
	}
}

func TestServeRequiresLiveAdaptersAndSufficientMemory(t *testing.T) {
	t.Parallel()
	for _, extra := range []map[string]string{{"PUSHD_SETTINGS": "fixed"}, {}} {
		extra["PUSHD_MODE"] = "serve"
		if _, err := readConfig(liveEnv(extra)); err == nil || !strings.Contains(err.Error(), "PUSHD_DEV_WEBHOOKS=live") {
			t.Fatalf("serve without every live adapter: %v", err)
		}
	}
	_, err := readConfig(liveEnv(custodyEnv(map[string]string{"PUSHD_MODE": "serve", "PUSHD_DEV_WEBHOOKS": "live"})))
	if err == nil || !strings.Contains(err.Error(), "PUSHD_FCM=live") {
		t.Fatalf("serve without live FCM: %v", err)
	}
	_, err = readConfig(liveEnv(map[string]string{"PUSHD_MODE": "serve", "PUSHD_DEV_WEBHOOKS": "live", "PUSHD_FCM": "live"}))
	if err == nil || !strings.Contains(err.Error(), "PUSHD_CUSTODY=live") {
		t.Fatalf("serve without live custody: %v", err)
	}
	appIntegrations := liveAppIntegrations()
	maps.Copy(appIntegrations, map[string]string{"PUSHD_MODE": "serve", "PUSHD_DEV_WEBHOOKS": "live", "PUSHD_FCM": "live"})
	base := custodyEnv(appIntegrations)
	_, err = readConfig(liveEnv(base))
	if err == nil || !strings.Contains(err.Error(), "PUSHD_SPEAKER_LEARNING=live") {
		t.Fatalf("serve without speaker learning: %v", err)
	}
	maps.Copy(base, map[string]string{
		"PUSHD_SPEAKER_LEARNING":             "live",
		"SPEAKER_LEARNING_TASKS_INVOKER_SA":  "learning@example.iam.gserviceaccount.com",
		"SPEAKER_LEARNING_TASKS_HANDLER_URL": "https://backend-sync.example/v1/speaker-learning-jobs/run",
		"PUSHD_SPEAKER_LEARNING_READBACK":    "approved",
	})
	// Every adapter live is 28 MiB a socket: the default 1000 sockets overrun a 512 MiB pod.
	_, err = readConfig(liveEnv(base))
	if err == nil || !strings.Contains(err.Error(), "pod memory limit") {
		t.Fatalf("serve at 1000 sockets: %v", err)
	}
	// D1 leaves projection refresh to the rebuild job and playback reads.
	base["FIRESTORE_PROJECT"] = prodFirestoreProject
	base["OMI_FLAGS_FIRESTORE_PROJECT"] = prodFirestoreProject
	base["OMI_FLAGS_FIRESTORE_DATABASE"] = "omi-flags"
	base["FIRESTORE_DATABASE_ID"] = "omi-uc1"
	base["PUSHD_MAX_SESSIONS"] = "13"
	cfg, err := readConfig(liveEnv(base))
	if err != nil || cfg.mode != modeServe || cfg.adapters.custody != adapterLive {
		t.Fatalf("valid live custody: mode %q, custody %q, error %v", cfg.mode, cfg.adapters.custody, err)
	}
	for _, key := range []string{"BUCKET_PRIVATE_CLOUD_SYNC", "ENCRYPTION_SECRET", producerProofCoverageKey, "FIRESTORE_DATABASE_ID"} {
		missing := maps.Clone(base)
		delete(missing, key)
		if _, err := readConfig(liveEnv(missing)); err == nil || !strings.Contains(err.Error(), key) {
			t.Errorf("serve without %s: %v", key, err)
		}
	}
}

func TestServeMemoryBudgetRefusesSessionsThePodCannotHold(t *testing.T) {
	t.Parallel()
	const limit = 512 << 20
	custody := adapterConfig{custody: adapterLive}
	if err := checkServeMemory(custody, 1000, limit); err == nil || !strings.Contains(err.Error(), "pod memory limit") {
		t.Fatalf("1000 custody sockets in 512 MiB: %v", err)
	}
	if err := checkServeMemory(custody, 16, limit); err != nil {
		t.Fatalf("16 custody sockets (320 MiB of 384 MiB): %v", err)
	}
	everything := adapterConfig{custody: adapterLive, appIntegrations: adapterLive, devWebhooks: adapterLive}
	for sessions, ok := range map[int]bool{13: true, 14: false, math.MaxInt: false} {
		if err := checkServeMemory(everything, sessions, limit); (err == nil) != ok {
			t.Errorf("%d sockets at 28 MiB: %v", sessions, err)
		}
	}
	for _, audio := range []adapterConfig{{appIntegrations: adapterLive}, {devWebhooks: adapterLive}} {
		if checkServeMemory(audio, 48, limit) != nil || checkServeMemory(audio, 49, limit) == nil {
			t.Errorf("audio-only %+v must hold 48 sockets at 8 MiB and refuse 49", audio)
		}
	}
	if err := checkServeMemory(adapterConfig{}, 100000, limit); err != nil {
		t.Fatalf("sockets with no live buffer: %v", err)
	}
	if err := checkServeMemory(custody, 16, 256<<20); err == nil {
		t.Fatal("a 256 MiB pod limit must lower the budget")
	}
}

func TestServeMemoryBudgetReadsThePodLimitAndNeverRefusesShadow(t *testing.T) {
	t.Parallel()
	// Shadow never applies the budget, whatever the limit and session count say.
	if _, err := readConfig(env(map[string]string{
		"PUSHD_MAX_SESSIONS": "100000", "PUSHD_POD_MEMORY_LIMIT_BYTES": "1",
	})); err != nil {
		t.Fatalf("shadow refused: %v", err)
	}
	if _, err := readConfig(liveEnv(map[string]string{
		"PUSHD_MAX_SESSIONS": "100000", "PUSHD_POD_MEMORY_LIMIT_BYTES": "garbage",
	})); err != nil {
		t.Fatalf("shadow with live settings refused: %v", err)
	}
	base := custodyEnv(liveAppIntegrations())
	maps.Copy(base, map[string]string{
		"PUSHD_MODE": "serve", "PUSHD_DEV_WEBHOOKS": "live", "PUSHD_FCM": "live",
		"PUSHD_SPEAKER_LEARNING":             "live",
		"SPEAKER_LEARNING_TASKS_INVOKER_SA":  "learning@example.iam.gserviceaccount.com",
		"SPEAKER_LEARNING_TASKS_HANDLER_URL": "https://backend-sync.example/v1/speaker-learning-jobs/run",
		"PUSHD_SPEAKER_LEARNING_READBACK":    "approved",
		"PUSHD_MAX_SESSIONS":                 "13",
	})
	// 13 sockets fit the default 512 MiB limit but exceed 256 MiB.
	for limit, refused := range map[string]bool{"": false, "536870912": false, "268435456": true} {
		base["PUSHD_POD_MEMORY_LIMIT_BYTES"] = limit
		_, err := readConfig(liveEnv(base))
		if (err != nil) != refused || (err != nil && !strings.Contains(err.Error(), "pod memory limit")) {
			t.Errorf("serve with pod limit %q: %v", limit, err)
		}
	}
	base["PUSHD_POD_MEMORY_LIMIT_BYTES"] = "512Mi"
	if _, err := readConfig(liveEnv(base)); err == nil || !strings.Contains(err.Error(), "PUSHD_POD_MEMORY_LIMIT_BYTES") {
		t.Fatalf("unparsable pod limit in serve: %v", err)
	}
}

// custodyEnv adds what PUSHD_CUSTODY=live needs.
func custodyEnv(extra map[string]string) map[string]string {
	values := map[string]string{
		"PUSHD_CUSTODY": "live", "BUCKET_PRIVATE_CLOUD_SYNC": "private",
		"ENCRYPTION_SECRET":      "0123456789abcdef0123456789abcdef",
		producerProofCoverageKey: "pusher,pushd",
		"HOSTNAME":               "prod-omi-pushd-0", "OMI_ENV_STAGE": "prod",
	}
	maps.Copy(values, extra)
	return values
}

func TestLiveCustodyNeedsServeLiveSettingsABucketAndAKey(t *testing.T) {
	t.Parallel()
	if cfg, err := readConfig(env(nil)); err != nil || cfg.adapters.custody != adapterOff {
		t.Fatalf("custody must default off: %+v, %v", cfg.adapters, err)
	}
	// Each case is refused by its own custody check.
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

func TestAppIntegrationsStayOffByDefaultAndRequireServeOIDCConfig(t *testing.T) {
	t.Parallel()
	if cfg, err := readConfig(env(nil)); err != nil || cfg.adapters.appIntegrations != adapterOff {
		t.Fatalf("app integrations must default off: %+v, %v", cfg.adapters, err)
	}
	for name, extra := range map[string]map[string]string{
		"live in shadow":   {"PUSHD_APP_INTEGRATIONS": "live"},
		"missing endpoint": {"PUSHD_MODE": "serve", "PUSHD_APP_INTEGRATIONS": "live"},
		"missing audience": {
			"PUSHD_MODE": "serve", "PUSHD_APP_INTEGRATIONS": "live",
			"PUSHD_APP_INTEGRATIONS_URL": "https://backend-sync.example/internal/pushd/realtime-integrations",
		},
	} {
		_, err := readConfig(liveEnv(extra))
		if err == nil || strings.Contains(err.Error(), "production adapter for") {
			t.Errorf("%s: %v", name, err)
		}
	}
	cfg, err := readConfig(liveEnv(map[string]string{
		"PUSHD_MODE": "serve", "PUSHD_APP_INTEGRATIONS": "live",
		"PUSHD_APP_INTEGRATIONS_URL":                    "https://backend-sync.example/internal/pushd/realtime-integrations",
		"PUSHD_APP_INTEGRATIONS_AUDIENCE":               "https://backend-sync.example",
		"PUSHD_APP_INTEGRATIONS_AUTHORIZATION_APPROVED": "true",
		"PUSHD_APP_INTEGRATIONS_HEADROOM_APPROVED":      "true",
	}))
	if err == nil || !strings.Contains(err.Error(), "PUSHD_DEV_WEBHOOKS=live") {
		t.Fatalf("live adapter config should pass its own gate before the remaining serve gates: %+v, %v", cfg.adapters, err)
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
		"fcm without webhooks":     {"PUSHD_FCM": "live"},
		"unknown fcm mode":         {"PUSHD_FCM": "on"},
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
		webhookkeys.EnumStatusKey(uid, webhookkeys.AudioBytes):  "true",
		webhookkeys.EnumSettingKey(uid, webhookkeys.AudioBytes): "http://127.0.0.1:9/hook,2",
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
	// Select live webhooks directly to isolate their wiring from the other serve gates.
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
	if _, err := bench.Raw.Doc("users/"+uid+"/conversations/card").Set(t.Context(), map[string]any{"status": "in_progress", "recording": true}); err != nil {
		t.Fatal(err)
	}
	if err := s.audio[pushd.AudioWebhook].Audio(t.Context(), uid, pushd.AudioItem{ConversationID: "card", SampleRate: 8000, Data: []byte{1, 2}}); err != nil {
		t.Fatal(err)
	}
	if value(m.webhookDeliveries.WithLabelValues("realtime_transcript", "not_configured")) != 1 ||
		value(m.webhookAttempts.WithLabelValues("audio_bytes", "unsafe")) != 1 ||
		value(m.webhookDeliveries.WithLabelValues("audio_bytes", "rejected")) != 1 {
		t.Fatal("developer webhooks were not wired to their ports")
	}

	// A cut through only the middle segment suppresses the entire queued batch.
	for key, setting := range map[string]string{
		webhookkeys.EnumStatusKey(uid, webhookkeys.RealtimeTranscript):  "true",
		webhookkeys.EnumSettingKey(uid, webhookkeys.RealtimeTranscript): "http://127.0.0.1:9/hook",
	} {
		if _, err := redis.Do(t.Context(), "SET", key, setting, "EX", "300"); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := bench.Raw.Doc("users/"+uid+"/conversations/card").Set(t.Context(), map[string]any{
		"recording": true, "status": "in_progress", "deleted_spans": []any{map[string]any{"start": 4, "end": 5}},
	}); err != nil {
		t.Fatal(err)
	}
	item := pushd.TranscriptItem{MemoryID: "card", Segments: []json.RawMessage{
		[]byte(`{"start":3,"end":4}`), []byte(`{"start":4,"end":5}`), []byte(`{"start":5,"end":6}`),
	}}
	if err := s.transcripts[sinkTranscriptWebhook].Transcript(t.Context(), uid, "ios", item); err != nil {
		t.Fatal(err)
	}
	if got := value(m.fragments.WithLabelValues("developer", "cancelled")); got != 3 {
		t.Fatalf("suppressed fragments = %v, want 3", got)
	}
	if value(m.fragments.WithLabelValues("developer", "delivered")) != 0 ||
		value(m.webhookAttempts.WithLabelValues("realtime_transcript", "unsafe")) != 0 {
		t.Fatal("partially cut batch reached the transport")
	}
}

// PUSHD_FCM selects the notifier. Live FCM reads the owner's tokens from Firestore, posts Python's message to the project's
// messages:send and counts the outcome, each device's code and its Firestore reads.
//
// Not parallel: the SDK ignores the accounting interceptors while the emulator variable is
// set, so the test clears it after reading it (as docstore's accounting test does).
func TestLiveFCMIsWiredAndMeasured(t *testing.T) {
	bench := docstoretest.Open(t)
	host := os.Getenv(docstoretest.HostEnv)
	t.Setenv(docstoretest.HostEnv, "")
	project := strings.SplitN(bench.Raw.Collection("users").Path, "/", 3)[1]
	if _, err := bench.Raw.Doc("users/u1/fcm_tokens/a").Set(t.Context(), map[string]any{"token": "tok"}); err != nil {
		t.Fatal(err)
	}
	var paths []string
	var mu sync.Mutex
	fcm := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		paths = append(paths, r.URL.Path)
		mu.Unlock()
		if _, err := io.WriteString(w, `{"name": "m"}`); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(fcm.Close)
	cfg, err := readConfig(liveEnv(map[string]string{"FIRESTORE_PROJECT": project, "FIRESTORE_EMULATOR_HOST": host}))
	if err != nil {
		t.Fatal(err)
	}
	m := newMetrics()
	shadow, closeShadow, err := openNotifier(t.Context(), cfg, m, nil, "")
	if _, isShadow := shadow.(unsentNotifier); err != nil || !isShadow || closeShadow() != nil {
		t.Fatalf("PUSHD_FCM=shadow notifier = %T, %v", shadow, err)
	}
	cfg.adapters.fcm = adapterLive
	sender, closeFCM, err := openNotifier(t.Context(), cfg, m, func(context.Context) (*http.Client, error) {
		return fcm.Client(), nil
	}, fcm.URL)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if closeErr := closeFCM(); closeErr != nil {
			t.Error(closeErr)
		}
	}()
	if err := sender.NotifyIfCurrent(t.Context(), "u1", "Webhook says", "**hi** there", func(context.Context) bool { return true }); err != nil {
		t.Fatal(err)
	}
	if err := sender.NotifyIfCurrent(t.Context(), "nobody", "Webhook says", "hello", func(context.Context) bool { return true }); err != nil {
		t.Fatal(err)
	}
	mu.Lock()
	defer mu.Unlock()
	if len(paths) != 1 || paths[0] != "/v1/projects/"+project+"/messages:send" ||
		value(m.fcmNotifications.WithLabelValues("sent")) != 1 || value(m.fcmNotifications.WithLabelValues("no_tokens")) != 1 ||
		value(m.fcmDevices.WithLabelValues("OK")) != 1 || value(m.firestoreReads.WithLabelValues("fcm_query")) < 1 {
		t.Fatalf("paths %v; notifications and devices not counted", paths)
	}
}

func TestLiveRedisTLSFollowsPythonEnv(t *testing.T) {
	t.Parallel()
	base := map[string]string{"REDIS_DB_PORT": "6380", "REDIS_DB_PASSWORD": "pw"}
	cfg, err := readConfig(liveEnv(base))
	if err != nil || cfg.adapters.redis.TLS || cfg.adapters.redis.TLSCA != "" {
		t.Fatalf("default redis = %+v, %v", cfg.adapters.redis, err)
	}
	maps.Copy(base, map[string]string{"REDIS_DB_TLS": "true", "REDIS_DB_TLS_CA_CERT": "/etc/redis/ca.pem"})
	cfg, err = readConfig(liveEnv(base))
	if err != nil || !cfg.adapters.redis.TLS || cfg.adapters.redis.TLSCA != "/etc/redis/ca.pem" {
		t.Fatalf("TLS redis = %+v, %v", cfg.adapters.redis, err)
	}
	base["REDIS_DB_TLS"] = "2"
	if _, err = readConfig(liveEnv(base)); err == nil || !strings.Contains(err.Error(), "REDIS_DB_TLS") {
		t.Fatalf("unknown REDIS_DB_TLS: %v", err)
	}
}

func TestServeHistoryStore(t *testing.T) {
	for _, tc := range []struct {
		name, project, database string
		valid                   bool
	}{
		{"no store", "", "", false},
		{"unrelated project", "demo-project", "omi-flags", false},
		{"default database", prodFirestoreProject, "", false},
		{"history rules", prodFirestoreProject, "omi-flags", true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			cfg := adapterConfig{devWebhooks: adapterLive}
			cfg.firestore.Project = prodFirestoreProject
			err := cfg.readFlagStore(env(map[string]string{"OMI_FLAGS_FIRESTORE_PROJECT": tc.project, "OMI_FLAGS_FIRESTORE_DATABASE": tc.database}))
			if (err == nil) != tc.valid {
				t.Fatalf("flag store error = %v", err)
			}
			if tc.valid && (cfg.flagStore.Project != tc.project || cfg.flagStore.Database != tc.database) {
				t.Fatal("serve worker lacks history rules")
			}
		})
	}
}
