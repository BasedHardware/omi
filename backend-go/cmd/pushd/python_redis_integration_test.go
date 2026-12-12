package main

import (
	"context"
	"encoding/json"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

const pythonPushdParityEnv = "OMI_DEVWEBHOOK_PYTHON_REDIS_PARITY"

type pythonPushdResult struct {
	Ready          bool  `json:"ready"`
	Enabled        *bool `json:"enabled"`
	SettingMatches *bool `json:"setting_matches"`
}

// The opt-in Python fixture writes the real enum keys, then this test reads settings, feeds
// a full audio second through the session buffer and queue, and delivers it through the
// production webhook adapter. The loopback target is refused by safehttp, so no request can
// leave the test process; the preloaded health count exercises the real auto-disable path.
// Settings use the real Firestore emulator, as the other pushd adapter tests do.
func TestPythonWrittenAudioSettingsReachSessionAndAutoDisable(t *testing.T) {
	if os.Getenv(pythonPushdParityEnv) != "1" {
		t.Skipf("set %s=1 to run the CPython/Redis pushd fixture", pythonPushdParityEnv)
	}
	redis := redistest.Open(t, os.Getenv)
	addr := os.Getenv(redistest.AddrEnv)
	host, port, err := net.SplitHostPort(addr)
	if err != nil {
		t.Fatalf("parse Redis test address: %v", err)
	}
	root, fixture := pushdPythonFixturePath(t)
	python := pushdPythonInterpreter(t)
	pythonEnv := pushdPythonEnv(root, host, port)
	probePushdPython(t, python, fixture, root, pythonEnv)

	uid := redistest.Unique(t, "pushdpy-")
	setting := "http://127.0.0.1:9/hook,1"
	written := runPushdPythonFixture(t, python, fixture, root, pythonEnv, "write", uid, "audio_bytes", setting)
	if written.Enabled == nil || !*written.Enabled || written.SettingMatches == nil || !*written.SettingMatches {
		t.Fatal("Python helpers did not write the enabled audio setting")
	}

	bench := docstoretest.Open(t)
	project := strings.SplitN(bench.Raw.Collection("users").Path, "/", 3)[1]
	if _, seedErr := bench.Raw.Doc("users/"+uid).Set(t.Context(), map[string]any{"private_cloud_sync_enabled": false}); seedErr != nil {
		t.Fatal("seed Firestore settings")
	}
	cfg, err := readConfig(liveEnv(map[string]string{
		"REDIS_DB_HOST": host, "REDIS_DB_PORT": port, "REDIS_DB_PASSWORD": os.Getenv(redistest.PasswordEnv),
		"FIRESTORE_PROJECT": project, "FIRESTORE_EMULATOR_HOST": os.Getenv(docstoretest.HostEnv),
	}))
	if err != nil {
		t.Fatal("read live adapter config")
	}
	cfg.adapters.devWebhooks = adapterLive
	m := newMetrics()
	s, closeSinks, err := openSinks(t.Context(), cfg, m)
	if err != nil {
		t.Fatal("open live settings and webhook adapters")
	}
	t.Cleanup(func() {
		if closeErr := closeSinks(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	got, err := s.settings.Settings(t.Context(), uid)
	if err != nil || got.WebhookSeconds == nil || *got.WebhookSeconds != 1 || got.AudioApps || got.PrivateCloudSync {
		t.Fatal("settings did not resolve Python-written audio configuration")
	}

	session := pushd.NewSession(pushd.Params{UID: uid, SampleRate: 8000}, "parity-session", false, got, nil)
	pcm := make([]byte, pushd.FlushBytes(8000, *got.WebhookSeconds))
	session.Handle(pushd.Frame{Op: pushd.OpAudio, Audio: pushd.Audio{PCM: pcm}}, time.Time{})
	queued := session.Audio.Take()
	if len(queued) != 1 || queued[0].Kind != pushd.AudioWebhook || queued[0].SampleRate != 8000 || len(queued[0].Data) != len(pcm) {
		t.Fatal("session did not buffer and enqueue one audio webhook batch")
	}
	defer session.Audio.Release(len(queued[0].Data))

	// Keep the health key's established spelling; settings-key encoding is shared separately.
	if _, err := redis.Do(t.Context(), "HSET", "dev_webhook_health:"+uid+":audio_bytes", "failure_count", "99"); err != nil {
		t.Fatal("prepare webhook health threshold")
	}
	if err := s.audio[pushd.AudioWebhook].Audio(t.Context(), uid, queued[0]); err != nil {
		t.Fatal("deliver queued audio item")
	}
	if value(m.webhookAttempts.WithLabelValues("audio_bytes", "unsafe")) != 1 ||
		value(m.webhookDeliveries.WithLabelValues("audio_bytes", "rejected")) != 1 {
		t.Fatal("queued audio did not reach the webhook delivery and rejection path")
	}
	var healthCount string
	if result, err := redis.Do(t.Context(), "HGET", "dev_webhook_health:"+uid+":audio_bytes", "failure_count"); err != nil {
		t.Fatal("read webhook health")
	} else {
		healthCount = result.Str
	}
	if healthCount != "100" {
		t.Fatal("webhook failure did not cross the auto-disable threshold")
	}
	readback := runPushdPythonFixture(t, python, fixture, root, pythonEnv, "read", uid, "audio_bytes", "")
	if readback.Enabled == nil || *readback.Enabled {
		t.Fatal("Python helper did not read the auto-disabled status")
	}
}

func pushdPythonFixturePath(t *testing.T) (string, string) {
	t.Helper()
	_, source, _, ok := runtime.Caller(0)
	if !ok {
		t.Fatal("locate Python Redis fixture")
	}
	root := filepath.Clean(filepath.Join(filepath.Dir(source), "../../../"))
	fixture := filepath.Join(root, "backend-go/internal/adapters/devwebhook/testdata/python_redis_fixture.py")
	return root, fixture
}

func pushdPythonInterpreter(t *testing.T) string {
	t.Helper()
	python := os.Getenv("PYTHON311")
	if python == "" {
		python = "python3.11"
	}
	path, err := exec.LookPath(python)
	if err != nil {
		t.Skip("CPython 3.11 is unavailable; Python Redis fixture skipped")
	}
	return path
}

func pushdPythonEnv(root, host, port string) []string {
	return []string{
		"PATH=" + os.Getenv("PATH"),
		"PYTHONPATH=" + filepath.Join(root, "backend"),
		"REDIS_DB_HOST=" + host,
		"REDIS_DB_PORT=" + port,
		"REDIS_DB_PASSWORD=" + os.Getenv(redistest.PasswordEnv),
	}
}

func probePushdPython(t *testing.T, python, fixture, root string, env []string) {
	t.Helper()
	ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, python, fixture, "probe", "", "", "")
	cmd.Dir, cmd.Env = root, env
	output, err := cmd.CombinedOutput()
	if ctx.Err() != nil {
		t.Fatal("Python Redis fixture import probe timed out")
	}
	if err != nil {
		message := string(output)
		if strings.Contains(message, "No module named") || strings.Contains(message, "requires CPython 3.11") || strings.Contains(message, "ImportError") {
			t.Skip("CPython 3.11 or backend Python dependencies unavailable; Python Redis fixture skipped")
		}
		t.Fatalf("Python Redis fixture import probe failed: %v", err)
	}
	var result pythonPushdResult
	decodeErr := json.Unmarshal(output, &result)
	if decodeErr != nil || !result.Ready {
		t.Fatal("Python Redis fixture import probe returned an invalid result")
	}
}

func runPushdPythonFixture(t *testing.T, python, fixture, root string, env []string,
	mode, uid, hook, setting string,
) pythonPushdResult {
	t.Helper()
	ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, python, fixture, mode, uid, hook, setting)
	cmd.Dir, cmd.Env = root, env
	output, err := cmd.CombinedOutput()
	if ctx.Err() != nil {
		t.Fatal("Python Redis fixture timed out")
	}
	if err != nil {
		t.Fatalf("Python Redis fixture %s failed: %v", mode, err)
	}
	var result pythonPushdResult
	decodeErr := json.Unmarshal(output, &result)
	if decodeErr != nil {
		t.Fatalf("decode Python Redis fixture result: %v", decodeErr)
	}
	return result
}
