package devwebhook

import (
	"context"
	"encoding/json"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

type pythonFixtureResult struct {
	Enabled        *bool `json:"enabled"`
	SettingMatches *bool `json:"setting_matches"`
}

const pythonRedisParityEnv = "OMI_DEVWEBHOOK_PYTHON_REDIS_PARITY"

// TestPythonRedisKeyParityForBothWebhookTypes exercises the checked-in Python enum and Redis
// helpers against the same real Redis server the Go adapter uses. Opt in with
// OMI_DEVWEBHOOK_PYTHON_REDIS_PARITY=1 and run with scripts/with-redis.sh.
func TestPythonRedisKeyParityForBothWebhookTypes(t *testing.T) {
	if os.Getenv(pythonRedisParityEnv) != "1" {
		t.Skipf("set %s=1 to run the CPython/Redis parity fixture", pythonRedisParityEnv)
	}

	redis := redistest.Open(t, os.Getenv)
	addr := os.Getenv(redistest.AddrEnv)
	host, port, err := net.SplitHostPort(addr)
	if err != nil {
		t.Fatalf("parse Redis test address: %v", err)
	}
	_, source, _, ok := runtime.Caller(0)
	if !ok {
		t.Fatal("locate Python Redis fixture")
	}
	root := filepath.Clean(filepath.Join(filepath.Dir(source), "../../../../"))
	fixture := filepath.Join(root, "backend-go/internal/adapters/devwebhook/testdata/python_redis_fixture.py")
	python := pythonFixtureInterpreter(t)
	pythonEnv := pythonRedisFixtureEnv(root, host, port)
	probePythonFixture(t, python, fixture, root, pythonEnv)

	rec := &recorder{}
	hooks, err := newWithTransport(redis, &waitClock{now: time.Date(2026, 12, 11, 0, 0, 0, 0, time.UTC)}, rec, rec,
		Config{Source: syntheticSource, RetryDelays: []time.Duration{}}, &http.Transport{})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(hooks.Close)
	for _, hook := range []Webhook{AudioBytes, RealtimeTranscript} {
		t.Run(string(hook), func(t *testing.T) {
			var requestCount atomic.Int32
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
				requestCount.Add(1)
				w.WriteHeader(http.StatusBadRequest)
			}))
			defer server.Close()

			uid := redistest.Unique(t, "pykeyparity-")
			setting := server.URL
			if hook == AudioBytes {
				setting += ",5"
			}
			written := runPythonRedisFixture(t, python, fixture, root, pythonEnv, "write", uid, hook, setting)
			if written.Enabled == nil || !*written.Enabled || written.SettingMatches == nil || !*written.SettingMatches {
				t.Fatalf("Python helpers did not write enabled URL setting: %+v", written)
			}

			resolved, outcome, err := hooks.target(t.Context(), uid, hook)
			if err != nil || outcome != "" || resolved != server.URL {
				t.Fatalf("Go target did not resolve the Python-written setting: outcome %q, error %v", outcome, err)
			}

			if _, healthErr := redis.Do(t.Context(), "HSET", healthKey(uid, hook), "failure_count", "99"); healthErr != nil {
				t.Fatal(healthErr)
			}
			if hook == AudioBytes {
				err = hooks.Audio(t.Context(), uid, pushd.AudioItem{SampleRate: 8000, Data: []byte{0, 0}})
			} else {
				err = hooks.Transcript(t.Context(), uid, "ios", segments(`{"text":"fixture"}`))
			}
			if err != nil {
				t.Fatalf("Go delivery: %v", err)
			}
			if got := requestCount.Load(); got != 1 {
				t.Fatalf("Go made %d HTTP requests, want 1", got)
			}

			readback := runPythonRedisFixture(t, python, fixture, root, pythonEnv, "read", uid, hook, "")
			if readback.Enabled == nil || *readback.Enabled {
				t.Fatalf("Python helper read enabled status after Go auto-disable: %+v", readback)
			}
			t.Logf("cross-language parity PASS: %s resolved its Python-written setting, executed Go auto-disable, and Python read enabled=false", hook)
		})
	}
}

func pythonFixtureInterpreter(t *testing.T) string {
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

func pythonRedisFixtureEnv(root, host, port string) []string {
	return []string{
		"PATH=" + os.Getenv("PATH"),
		"PYTHONPATH=" + filepath.Join(root, "backend"),
		"REDIS_DB_HOST=" + host,
		"REDIS_DB_PORT=" + port,
		"REDIS_DB_PASSWORD=" + os.Getenv(redistest.PasswordEnv),
	}
}

func probePythonFixture(t *testing.T, python, fixture, root string, env []string) {
	t.Helper()
	ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, python, fixture, "probe", "", "", "")
	cmd.Dir = root
	cmd.Env = env
	output, err := cmd.CombinedOutput()
	if ctx.Err() != nil {
		t.Fatal("Python Redis fixture import probe timed out")
	}
	if err != nil {
		message := string(output)
		if strings.Contains(message, "No module named") || strings.Contains(message, "requires CPython 3.11") ||
			strings.Contains(message, "ImportError") {
			t.Skip("CPython 3.11 or backend Python dependencies unavailable; Python Redis fixture skipped")
		}
		t.Fatalf("Python Redis fixture import probe failed: %v", err)
	}
	var result struct {
		Ready bool `json:"ready"`
	}
	decodeErr := json.Unmarshal(output, &result)
	if decodeErr != nil || !result.Ready {
		t.Fatal("Python Redis fixture import probe returned an invalid result")
	}
}

func runPythonRedisFixture(t *testing.T, python, fixture, root string, env []string,
	mode, uid string, hook Webhook, setting string,
) pythonFixtureResult {
	t.Helper()
	ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, python, fixture, mode, uid, string(hook), setting)
	cmd.Dir = root
	cmd.Env = env
	output, err := cmd.CombinedOutput()
	if ctx.Err() != nil {
		t.Fatal("Python Redis fixture timed out")
	}
	if err != nil {
		t.Fatalf("Python Redis fixture %s failed: %v", mode, err)
	}
	var result pythonFixtureResult
	decodeErr := json.Unmarshal(output, &result)
	if decodeErr != nil {
		t.Fatalf("decode Python fixture output: %v", decodeErr)
	}
	return result
}
