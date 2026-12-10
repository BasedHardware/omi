package main

import (
	"maps"
	"testing"
	"time"
)

func env(values map[string]string) lookupEnv {
	return func(key string) (string, bool) {
		v, ok := values[key]
		return v, ok
	}
}

func TestConfigDefaultsToShadowAndChecksLiveSettings(t *testing.T) {
	t.Parallel()
	cfg, err := readConfig(env(nil))
	if err != nil || cfg.mode != modeShadow || cfg.receiveTimeout != 300*time.Second ||
		cfg.drainTimeout != 30*time.Second || cfg.maxSessions != 1000 {
		t.Fatalf("defaults = %+v, %v", cfg, err)
	}
	live := map[string]string{
		"PUSHD_MODE": "live", "FIRESTORE_PROJECT": "based-hardware", "FIRESTORE_DATABASE_ID": "omi-uc1",
		"BUCKET_PRIVATE_CLOUD_SYNC": "private", "ENCRYPTION_SECRET": "0123456789abcdef0123456789abcdef",
	}
	if cfg, err = readConfig(env(live)); err != nil || cfg.mode != modeLive || cfg.live.privateBucket != "private" ||
		cfg.live.firestoreDatabase != "omi-uc1" {
		t.Fatalf("live config = %+v, %v", cfg.live, err)
	}
	for key, value := range map[string]string{
		"FIRESTORE_PROJECT": "", "BUCKET_PRIVATE_CLOUD_SYNC": "", "ENCRYPTION_SECRET": "short",
		"FIRESTORE_DATABASE_ID": "(default)",
	} {
		bad := maps.Clone(live)
		bad[key] = value
		if _, badErr := readConfig(env(bad)); badErr == nil {
			t.Errorf("live with %s=%q must be refused", key, value)
		}
	}
	for key, value := range map[string]string{
		"PUSHD_MODE": "serve", "PUSHD_MAX_SESSIONS": "0", "PUSHD_RECEIVE_TIMEOUT": "-1s",
		"PUSHD_MAX_FRAME_BYTES": "10", "PUSHD_SHADOW_WEBHOOK_SECONDS": "x",
	} {
		if _, badErr := readConfig(env(map[string]string{key: value})); badErr == nil {
			t.Errorf("%s=%s must be refused", key, value)
		}
	}
	cfg, err = readConfig(env(map[string]string{
		"PUSHD_SHADOW_AUDIO_APPS": "true", "PUSHD_SHADOW_WEBHOOK_SECONDS": "5", "PUSHD_DRAIN_TIMEOUT": "2s",
	}))
	if err != nil || !cfg.shadowSettings.AudioApps || *cfg.shadowSettings.WebhookSeconds != 5 || cfg.drainTimeout != 2*time.Second {
		t.Fatalf("shadow settings = %+v, %v", cfg, err)
	}
}
