package main

import (
	"errors"
	"fmt"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

type lookupEnv func(string) (string, bool)

// config is every environment input, read once at startup.
type config struct {
	addr string
	// mode is "shadow" or "serve". serve starts only when every port has a production
	// adapter and its gates pass (adapters.go checkServe); README.md has the gate.
	mode       string
	mirrorOnly bool
	// maxSessions bounds concurrent sockets; excess sockets are accepted and closed 1013.
	maxSessions int
	// maxFrameBytes bounds one inbound WebSocket message (read limit).
	maxFrameBytes int64
	// receiveTimeout is WS_RECEIVE_TIMEOUT: no frame for this long closes the socket 1011.
	receiveTimeout   time.Duration
	consumerInterval time.Duration
	// drainTimeout is BG_DRAIN_TIMEOUT: how long a closed socket's queues may drain.
	drainTimeout time.Duration
	// shutdownGrace is the total SIGTERM budget for natural exits and staggered 1012 closes.
	shutdownGrace time.Duration
	jitter        time.Duration
	// custodyDrainGrace is how long SIGTERM lets closed private-cloud sockets clear and seal
	// before their drains are cancelled and each settled one is abandoned.
	custodyDrainGrace time.Duration
	// shadowSettings are the switches every session uses while PUSHD_SETTINGS=fixed.
	shadowSettings pushd.Settings
	// adapters selects the production adapters.
	adapters adapterConfig
	// A configured secret always requires a matching X-Pusher-Secret header.
	metricsSecret        string
	sharedSecret         []byte
	sharedSecretRequired bool
}

const (
	modeShadow = "shadow"
	modeServe  = "serve"
)

func readConfig(lookup lookupEnv) (config, error) {
	cfg := config{
		jitter: drainJitter(lookup), addr: ":8080", mode: modeShadow, maxSessions: 1000, maxFrameBytes: 16 << 20,
		receiveTimeout: 300 * time.Second, drainTimeout: 30 * time.Second, custodyDrainGrace: 30 * time.Second,
	}
	if v, ok := lookup("PUSHD_ADDR"); ok && v != "" {
		cfg.addr = v
	}
	if v, ok := lookup("PUSHER_SHARED_SECRET"); ok && v != "" {
		cfg.sharedSecret = []byte(v)
	}
	cfg.metricsSecret, _ = lookup("METRICS_SECRET")
	required, _ := lookup("PUSHER_SHARED_SECRET_REQUIRED")
	switch strings.ToLower(strings.TrimSpace(required)) {
	case "1", "true", "on", "yes":
		cfg.sharedSecretRequired = true
	}
	if v, ok := lookup("PUSHD_MODE"); ok && v != "" {
		cfg.mode = v
	}
	switch cfg.mode {
	case "mirror":
		// Reuse every shadow adapter gate. Only the authenticated mirror route is mounted.
		cfg.mode, cfg.mirrorOnly = modeShadow, true
		if strings.TrimSpace(string(cfg.sharedSecret)) == "" {
			return config{}, errors.New("mirror needs PUSHER_SHARED_SECRET")
		}
	case modeShadow, modeServe:
	default:
		return config{}, fmt.Errorf("PUSHD_MODE must be mirror, %q or %q", modeShadow, modeServe)
	}
	var err error
	if cfg.maxSessions, err = intEnv(lookup, "PUSHD_MAX_SESSIONS", cfg.maxSessions, 1); err != nil {
		return config{}, err
	}
	// Serving without a production adapter for every port would silently drop work, so
	// the adapter check refuses it at startup, like Python's _validate_static_capabilities.
	// serve is also refused when maxSessions sockets could exceed the pod's memory.
	if cfg.adapters, err = readAdapterConfig(lookup, cfg.mode, cfg.maxSessions); err != nil {
		return config{}, err
	}
	if cfg.adapters.devWebhooks == adapterLive {
		return config{}, errors.New("PUSHD_DEV_WEBHOOKS=live requires delivery checks before each POST; this build supports shadow and mirror only")
	}
	if cfg.mirrorOnly && cfg.adapters.settings != adapterLive {
		return config{}, errors.New("mirror needs live private-cloud settings")
	}
	frame, err := intEnv(lookup, "PUSHD_MAX_FRAME_BYTES", int(cfg.maxFrameBytes), 1024)
	if err != nil {
		return config{}, err
	}
	cfg.maxFrameBytes = int64(frame)
	for _, d := range []struct {
		key string
		dst *time.Duration
	}{
		{"PUSHD_RECEIVE_TIMEOUT", &cfg.receiveTimeout}, {"PUSHD_DRAIN_TIMEOUT", &cfg.drainTimeout},
		{"PUSHD_SHUTDOWN_GRACE", &cfg.shutdownGrace}, {"PUSHD_CUSTODY_DRAIN_GRACE", &cfg.custodyDrainGrace},
	} {
		if durationErr := durationEnv(lookup, d.key, d.dst); durationErr != nil {
			return config{}, durationErr
		}
	}
	if cfg.receiveTimeout == 0 {
		return config{}, errors.New("PUSHD_RECEIVE_TIMEOUT must be positive")
	}
	cfg.shadowSettings, err = readShadowSettings(lookup)
	return cfg, err
}

func readShadowSettings(lookup lookupEnv) (pushd.Settings, error) {
	var s pushd.Settings
	if v, _ := lookup("PUSHD_SHADOW_AUDIO_APPS"); v == "true" {
		s.AudioApps = true
	}
	if v, ok := lookup("PUSHD_SHADOW_WEBHOOK_SECONDS"); ok && v != "" {
		n, err := strconv.Atoi(strings.TrimSpace(v))
		if err != nil {
			return pushd.Settings{}, errors.New("PUSHD_SHADOW_WEBHOOK_SECONDS must be an integer")
		}
		s.WebhookSeconds = &n
	}
	return s, nil
}

func intEnv(lookup lookupEnv, key string, fallback, minimum int) (int, error) {
	v, ok := lookup(key)
	if !ok || v == "" {
		return fallback, nil
	}
	n, err := strconv.Atoi(strings.TrimSpace(v))
	if err != nil || n < minimum {
		return 0, fmt.Errorf("%s must be an integer of at least %d", key, minimum)
	}
	return n, nil
}

func int64Env(lookup lookupEnv, key string, fallback, minimum int64) (int64, error) {
	v, ok := lookup(key)
	if !ok || v == "" {
		return fallback, nil
	}
	n, err := strconv.ParseInt(strings.TrimSpace(v), 10, 64)
	if err != nil || n < minimum {
		return 0, fmt.Errorf("%s must be an integer of at least %d", key, minimum)
	}
	return n, nil
}

func durationEnv(lookup lookupEnv, key string, dst *time.Duration) error {
	v, ok := lookup(key)
	if !ok || v == "" {
		return nil
	}
	d, err := time.ParseDuration(strings.TrimSpace(v))
	if err != nil || d < 0 {
		return fmt.Errorf("%s must be a non-negative duration such as 30s", key)
	}
	*dst = d
	return nil
}
