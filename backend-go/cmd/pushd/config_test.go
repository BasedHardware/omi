package main

import (
	"testing"
	"time"
)

func env(values map[string]string) lookupEnv {
	return func(key string) (string, bool) {
		v, ok := values[key]
		return v, ok
	}
}

func TestConfigDefaultsToShadowAndRefusesServeWithoutAdapters(t *testing.T) {
	t.Parallel()
	cfg, err := readConfig(env(nil))
	if err != nil || cfg.mode != modeShadow || cfg.receiveTimeout != 300*time.Second ||
		cfg.drainTimeout != 30*time.Second || cfg.maxSessions != 1000 {
		t.Fatalf("defaults = %+v, %v", cfg, err)
	}
	if _, serveErr := readConfig(env(map[string]string{"PUSHD_MODE": "serve"})); serveErr == nil {
		t.Fatal("serve mode must be refused until its adapters exist")
	}
	if _, zeroErr := readConfig(env(map[string]string{"PUSHD_RECEIVE_TIMEOUT": "0s"})); zeroErr == nil {
		t.Fatal("a zero receive timeout closes every socket at admission")
	}
	for key, value := range map[string]string{
		"PUSHD_MODE": "other", "PUSHD_MAX_SESSIONS": "0", "PUSHD_RECEIVE_TIMEOUT": "-1s",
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
