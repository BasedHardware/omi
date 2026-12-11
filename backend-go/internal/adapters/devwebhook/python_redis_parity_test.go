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

	addr := os.Getenv(redistest.AddrEnv)
	host, port, err := net.SplitHostPort(addr)
	if err != nil {
		t.Fatalf("parse Redis test address: %v", err)
	}

	b := open(t, http.DefaultTransport, Config{RetryDelays: []time.Duration{}})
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
			written := runPythonRedisFixture(t, "write", uid, hook, setting, host, port)
			if written.Enabled == nil || !*written.Enabled || written.SettingMatches == nil || !*written.SettingMatches {
				t.Fatalf("Python helpers did not write enabled URL setting: %+v", written)
			}

			resolved, outcome, err := b.hooks.target(t.Context(), uid, hook)
			if err != nil || outcome != "" || resolved != server.URL {
				t.Fatalf("Go target resolved %q with outcome %q, error %v", resolved, outcome, err)
			}

			if _, err := b.redis.Do(t.Context(), "HSET", healthKey(uid, hook), "failure_count", "99"); err != nil {
				t.Fatal(err)
			}
			if hook == AudioBytes {
				err = b.hooks.Audio(t.Context(), uid, pushd.AudioItem{SampleRate: 8000, Data: []byte{0, 0}})
			} else {
				err = b.hooks.Transcript(t.Context(), uid, "ios", segments(`{"text":"fixture"}`))
			}
			if err != nil {
				t.Fatalf("Go delivery: %v", err)
			}
			if got := requestCount.Load(); got != 1 {
				t.Fatalf("Go made %d HTTP requests, want 1", got)
			}

			readback := runPythonRedisFixture(t, "read", uid, hook, "", host, port)
			if readback.Enabled == nil || *readback.Enabled {
				t.Fatalf("Python helper read enabled status after Go auto-disable: %+v", readback)
			}
			t.Logf("cross-language parity PASS: %s resolved its Python-written setting, executed Go auto-disable, and Python read enabled=false", hook)
		})
	}
}

func runPythonRedisFixture(t *testing.T, mode, uid string, hook Webhook, setting, host, port string) pythonFixtureResult {
	t.Helper()
	_, source, _, ok := runtime.Caller(0)
	if !ok {
		t.Fatal("locate Python Redis fixture")
	}
	root := filepath.Clean(filepath.Join(filepath.Dir(source), "../../../../"))
	fixture := filepath.Join(root, "backend-go/internal/adapters/devwebhook/testdata/python_redis_fixture.py")
	ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
	defer cancel()
	python := os.Getenv("PYTHON311")
	if python == "" {
		python = "python3.11"
	}
	cmd := exec.CommandContext(ctx, python, fixture, mode, uid, string(hook), setting)
	cmd.Dir = root
	cmd.Env = append(os.Environ(),
		"PYTHONPATH="+filepath.Join(root, "backend"),
		"REDIS_DB_HOST="+host,
		"REDIS_DB_PORT="+port,
		"REDIS_DB_PASSWORD="+os.Getenv(redistest.PasswordEnv),
	)
	output, err := cmd.CombinedOutput()
	if ctx.Err() != nil {
		t.Fatalf("Python Redis fixture timed out: %v", ctx.Err())
	}
	if err != nil {
		t.Fatalf("Python Redis fixture %s failed: %v\n%s", mode, err, strings.TrimSpace(string(output)))
	}
	var result pythonFixtureResult
	if err := json.Unmarshal(output, &result); err != nil {
		t.Fatalf("decode Python fixture output %q: %v", output, err)
	}
	return result
}
