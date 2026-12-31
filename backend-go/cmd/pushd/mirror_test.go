package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/coder/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

type mirrorLogs chan []byte

func (l mirrorLogs) Write(p []byte) (int, error) { l <- bytes.Clone(p); return len(p), nil }

// Same synthetic wire streams and fixed per-socket key as test_custody_mirror.py.
func TestMirrorParity(t *testing.T) {
	noise := make([]byte, 32000)
	for i := range noise {
		noise[i] = byte(i % 256)
	}
	silence := make([]byte, 16000)
	steady := [][]byte{audioFrame(0, noise)}
	for i := 2; i < 61; i++ {
		steady = append(steady, audioFrame(float64(i), silence))
	}
	cases := []struct {
		name             string
		frames           [][]byte
		windows, samples int
		digest           string
	}{
		{"steady", steady, 2, 488000, "362446b34e79ea3bbe93e19964d80789ff1133109717cc2c9d9e5b84754e1e71"},
		{"switch", [][]byte{audioFrame(0, silence), frameOf(103, "a"), audioFrame(1, noise), frameOf(103, "b"), audioFrame(3, silence), frameOf(104, `{"conversation_id":"b","finalization_route":"external"}`), audioFrame(4, noise)}, 4, 48000, "a12c17c0c0ad021212a49e3e542dcdcf1c7655fde4b4b18f6d3985f34618b7d7"},
		{"reconnect", [][]byte{frameOf(103, "b"), audioFrame(4, noise), audioFrame(4, noise), audioFrame(5.5, silence), audioFrame(7, silence)}, 2, 28000, "aa48ecd864d571f2b33f771627807dab15128f128d70111961f435c5a6961989"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			logs := make(mirrorLogs, 10)
			r := newRecorder(pushd.Settings{PrivateCloudSync: true, AudioApps: true})
			cfg, err := readConfig(liveEnv(map[string]string{"PUSHD_MODE": "mirror", "PUSHER_SHARED_SECRET": "fixture"}))
			if err != nil {
				t.Fatal(err)
			}
			s := newServer(cfg, r.sinks(), newMetrics(), slog.New(slog.NewJSONHandler(logs, nil)))
			ctx, cancel := context.WithTimeout(t.Context(), ioTimeout)
			defer cancel()
			srv := httptest.NewServer(s.routes(ctx))
			defer srv.Close()
			id := strings.Repeat("1", 32)
			url := "ws" + strings.TrimPrefix(srv.URL, "http") + mirrorPath + "?sample_rate=8000&audio_timeline=2&mirror_id=" + id
			headers := http.Header{"X-Mirror-Owner": {"private-uid"}, "X-Mirror-Key": {strings.Repeat("0", 64)}}
			opts := &websocket.DialOptions{HTTPHeader: headers}
			for _, secret := range []string{"", "wrong"} {
				if secret != "" {
					headers.Set(sharedSecretHeader, secret)
				}
				_, refused, dialErr := websocket.Dial(ctx, url, opts)
				closeBody(t, refused)
				if dialErr == nil || refused == nil || refused.StatusCode != http.StatusForbidden {
					t.Fatal("expected authentication refusal")
				}
			}
			headers.Set(sharedSecretHeader, "fixture")
			ws, resp, err := websocket.Dial(ctx, url, opts)
			closeBody(t, resp)
			if err != nil {
				t.Fatal(err)
			}
			readOne(t, ws)
			for _, f := range tc.frames {
				send(t, ws, f)
			}
			if err := ws.Close(websocket.StatusNormalClosure, ""); err != nil {
				t.Fatal(err)
			}
			select {
			case line := <-logs:
				var row struct {
					Event   string `json:"event"`
					Digest  string `json:"digest"`
					Windows int    `json:"windows"`
					Samples int    `json:"samples"`
					ID      string `json:"mirror_id"`
				}
				if json.Unmarshal(line, &row) != nil || row.Event != "custody_mirror" || row.ID != id || row.Digest != tc.digest || row.Windows != tc.windows || row.Samples != tc.samples || bytes.Contains(line, []byte("private-uid")) {
					t.Fatalf("unexpected log %s", line)
				}
			case <-time.After(ioTimeout):
				t.Fatal("no mirror log")
			}
			if tr, a, sp := r.snapshot(); len(tr)+a+sp != 0 {
				t.Fatal("mirror dispatched side effects")
			}
		})
	}
}

func TestMirrorRefusesServeAndInvalidID(t *testing.T) {
	for _, mode := range []string{modeServe, modeShadow} {
		cfg := testConfig()
		cfg.sharedSecret = []byte("fixture")
		cfg.mode = mode
		h := startHarness(t, cfg, newRecorder(pushd.Settings{PrivateCloudSync: true}).sinks())
		id := strings.Repeat("1", 32)
		if mode == modeShadow {
			id = "private-uid"
		}
		if status := h.get(t, mirrorPath+"?uid=x&mirror_id="+id); status != http.StatusForbidden && status != http.StatusNotFound {
			t.Fatalf("unexpected status %d", status)
		}
	}
}

func TestMirrorRequiresSecretAndLiveSettings(t *testing.T) {
	for _, secret := range []string{"", "   "} {
		if _, err := readConfig(liveEnv(map[string]string{"PUSHD_MODE": "mirror", "PUSHER_SHARED_SECRET": secret})); err == nil {
			t.Fatal("accepted empty secret")
		}
	}
	if _, err := readConfig(env(map[string]string{"PUSHD_MODE": "mirror", "PUSHER_SHARED_SECRET": "fixture"})); err == nil {
		t.Fatal("accepted fixed settings")
	}
	cfg := testConfig()
	cfg.mirrorOnly = true
	h := startHarness(t, cfg, newRecorder(pushd.Settings{}).sinks())
	for _, path := range []string{mirrorPath, "/v1/trigger/listen"} {
		if status := h.get(t, path); status != http.StatusNotFound {
			t.Fatalf("unexpected status %d", status)
		}
	}
}

// Mirror reads live settings while Python owns all delivery.
func TestMirrorKeepsDeliveryAdaptersDark(t *testing.T) {
	t.Parallel()
	values := map[string]string{"PUSHD_MODE": "mirror", "PUSHER_SHARED_SECRET": "fixture"}
	cfg, err := readConfig(liveEnv(values))
	if err != nil {
		t.Fatal(err)
	}
	a := cfg.adapters
	if a.appIntegrations != adapterOff || a.fcm != adapterShadow || a.speakerLearning != adapterShadow {
		t.Fatalf("mirror defaults: apps=%q fcm=%q learning=%q", a.appIntegrations, a.fcm, a.speakerLearning)
	}
	for _, flag := range []string{"PUSHD_APP_INTEGRATIONS", "PUSHD_FCM", "PUSHD_SPEAKER_LEARNING"} {
		values[flag] = "live"
		_, err := readConfig(liveEnv(values))
		delete(values, flag)
		if err == nil || !strings.Contains(err.Error(), flag+"=live") {
			t.Errorf("mirror with %s=live: %v", flag, err)
		}
	}
}

func TestMirrorProbe(t *testing.T) {
	const digest = "6be8637ebf1250cf1e650ab6d31cb660090323a1e347b7397f3c0d523fa746ac"
	const secret = "fixture-secret"
	values := map[string]string{"PUSHD_MODE": "mirror", "PUSHER_SHARED_SECRET": secret}
	cfg, err := readConfig(liveEnv(values))
	if err != nil {
		t.Fatal(err)
	}
	logs := make(mirrorLogs, 10)
	r := newRecorder(pushd.Settings{PrivateCloudSync: true, AudioApps: true})
	s := newServer(cfg, r.sinks(), newMetrics(), slog.New(slog.NewJSONHandler(logs, nil)))
	srv := httptest.NewServer(s.routes(t.Context()))
	defer srv.Close()
	values["PUSHD_ADDR"] = srv.Listener.Addr().String()
	var out bytes.Buffer
	if mirrorProbe([]string{"-uid", "synthetic", "-seed", "step3"}, liveEnv(values), &out) != 0 {
		t.Fatal("probe failed")
	}
	select {
	case line := <-logs:
		var row struct {
			Event   string `json:"event"`
			ID      string `json:"mirror_id"`
			Windows int    `json:"windows"`
			Samples int    `json:"samples"`
			Digest  string `json:"digest"`
		}
		if json.Unmarshal(line, &row) != nil || row.Event != "custody_mirror" || len(row.ID) != 32 || row.Windows != 4 || row.Samples != 64000 || row.Digest != digest {
			t.Fatal("unexpected mirror log")
		}
		want := "mirror_id=" + row.ID + " windows=4 samples=64000 digest=" + digest + " saw103=true close_code=1000\n"
		key := sha256.Sum256([]byte("step3"))
		if out.String() != want || strings.Contains(out.String(), secret) || strings.Contains(out.String(), hex.EncodeToString(key[:])) {
			t.Fatal("unexpected or sensitive probe output")
		}
	case <-time.After(ioTimeout):
		t.Fatal("missing mirror log")
	}
	if tr, a, sp := r.snapshot(); len(tr)+a+sp != 0 {
		t.Fatal("probe dispatched side effects")
	}
}

func TestMirrorProbeRefusals(t *testing.T) {
	calls := make(chan struct{}, 4)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls <- struct{}{}
		http.Error(w, r.Header.Get(sharedSecretHeader)+r.Header.Get("X-Mirror-Key"), http.StatusNotFound)
	}))
	defer srv.Close()
	args := []string{"-seed", "step3", "-uid", "synthetic"}
	for _, tc := range []struct {
		mode, secret string
		args         []string
		wantCalls    int
	}{
		{"mirror", "", args, 0},
		{"shadow", "fixture-secret", args, 0},
		{"mirror", "fixture-secret", args[:2], 0},
		{"mirror", "fixture-secret", args, 1}, // route absent
	} {
		lookup := liveEnv(map[string]string{"PUSHD_MODE": tc.mode, "PUSHER_SHARED_SECRET": tc.secret, "PUSHD_ADDR": srv.Listener.Addr().String()})
		var out bytes.Buffer
		if mirrorProbe(tc.args, lookup, &out) == 0 || len(calls) != tc.wantCalls {
			t.Fatal("expected refusal")
		}
		key := sha256.Sum256([]byte("step3"))
		if strings.Contains(out.String(), "fixture-secret") || strings.Contains(out.String(), hex.EncodeToString(key[:])) {
			t.Fatal("sensitive refusal output")
		}
	}
}
