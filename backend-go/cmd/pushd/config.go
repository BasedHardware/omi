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
	// mode is always "shadow" in this build: see README.md for the serving gate.
	mode string
	// maxSessions bounds concurrent sockets; excess sockets are accepted and closed 1013.
	maxSessions int
	// maxFrameBytes bounds one inbound WebSocket message (read limit).
	maxFrameBytes int64
	// receiveTimeout is WS_RECEIVE_TIMEOUT: no frame for this long closes the socket 1011.
	receiveTimeout time.Duration
	// drainTimeout is BG_DRAIN_TIMEOUT: how long a closed socket's queues may drain.
	drainTimeout time.Duration
	// shutdownGrace is how long SIGTERM waits for sockets to end before closing them 1012.
	shutdownGrace time.Duration
	// finalizeTimeout bounds process-scoped finalization tasks at shutdown.
	finalizeTimeout time.Duration
	// shadowSettings are the switches every shadow session uses, to exercise buffering.
	shadowSettings pushd.Settings
}

const (
	modeShadow = "shadow"
	modeServe  = "serve"
)

func readConfig(lookup lookupEnv) (config, error) {
	cfg := config{
		addr: ":8080", mode: modeShadow, maxSessions: 1000, maxFrameBytes: 4 << 20,
		receiveTimeout: 300 * time.Second, drainTimeout: 30 * time.Second,
		shutdownGrace: 0, finalizeTimeout: 30 * time.Second,
	}
	if v, ok := lookup("PUSHD_ADDR"); ok && v != "" {
		cfg.addr = v
	}
	if v, ok := lookup("PUSHD_MODE"); ok && v != "" {
		cfg.mode = v
	}
	switch cfg.mode {
	case modeShadow:
	case modeServe:
		// Serving needs finalization, custody, speaker learning and
		// delivery adapters that this build does not have. Refuse at startup, like Python's
		// _validate_static_capabilities, instead of silently dropping work.
		return config{}, errors.New("PUSHD_MODE=serve needs the finalization, custody, speaker-learning and " +
			"delivery adapters listed in cmd/pushd/README.md; this build runs shadow only")
	default:
		return config{}, fmt.Errorf("PUSHD_MODE must be %q or %q", modeShadow, modeServe)
	}
	var err error
	if cfg.maxSessions, err = intEnv(lookup, "PUSHD_MAX_SESSIONS", cfg.maxSessions, 1); err != nil {
		return config{}, err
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
		{"PUSHD_SHUTDOWN_GRACE", &cfg.shutdownGrace}, {"PUSHD_FINALIZE_TIMEOUT", &cfg.finalizeTimeout},
	} {
		if durationErr := durationEnv(lookup, d.key, d.dst); durationErr != nil {
			return config{}, durationErr
		}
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
