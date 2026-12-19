package main

import (
	"errors"
	"fmt"
	"math"
	"net"
	"net/netip"
	"net/url"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/gatewayproviders"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/gatewaystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type lookupEnv func(string) (string, bool)

const (
	// This standalone draft only accepts loopback addresses.
	defaultListenAddr = "127.0.0.1:8081"
	defaultOpsAddr    = "127.0.0.1:9091"
	defaultShutdown   = 30 * time.Second
	defaultDrainDelay = 5 * time.Second
	defaultMaxSeries  = 500
	minLogSaltBytes   = 16
)

// config is the process's typed configuration, read once at start-up.
type config struct {
	policyLookup lookupEnv
	shell        apix.Config
	firestore    docstore.Config
	unit         gateway.Config
	store        gatewaystore.Config
	providers    gatewayproviders.Config
}

// envKeys lists every key the binary reads, for -print-env.
func envKeys() []string {
	return []string{
		"GATEWAYD_LISTEN_ADDR", "GATEWAYD_OPS_ADDR", "GATEWAYD_LOG_SALT",
		"OMI_LLM_GATEWAY_SERVICE_TOKEN", "LLM_GATEWAY_SERVICE_TOKEN", "LLM_GATEWAY_ALLOWED_CALLERS",
		"LLM_GATEWAY_IDEMPOTENCY_ENABLED", "LLM_GATEWAY_IDEMPOTENCY_ENVIRONMENT", "LLM_GATEWAY_IDEMPOTENCY_CUSTOMER_PROJECT",
		"LLM_GATEWAY_IDEMPOTENCY_ENCRYPTION_SECRET", "ENCRYPTION_SECRET", "LLM_GATEWAY_IDEMPOTENCY_SECONDARY_ENCRYPTION_SECRET",
		"LLM_GATEWAY_ACCOUNTING_ENABLED", "LLM_GATEWAY_ATTEMPTS_TTL", "FIRESTORE_DATABASE_ID", "FIRESTORE_EMULATOR_HOST",
		"DREAM_ON_DEMAND_ENABLED", "LLM_GATEWAY_OUTLINE_EXPLICIT_CACHE", "LLM_GATEWAY_FLEX_FIRST_LANES", "LLM_GATEWAY_FLEX_FIRST_TIMEOUT_MS",
		"LLM_GATEWAY_BACKGROUND_FLEX_RETRY", "LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX", "LLM_GATEWAY_BACKGROUND_SUMMARY_FLEX", "OMI_VERTEX_PT_MODEL", "OMI_VERTEX_RESERVATION_STATES",
		"OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MAX_RESPONSE_BYTES",
	}
}

var projectID = regexp.MustCompile(`^[a-z][a-z0-9-]{4,28}[a-z0-9]$`)

func readConfig(env lookupEnv) (config, error) {
	get := func(key string) string {
		value, _ := env(key)
		return strings.TrimSpace(value)
	}
	cfg := config{policyLookup: env, shell: apix.Config{
		Addr: orDefault(get("GATEWAYD_LISTEN_ADDR"), defaultListenAddr), OpsAddr: orDefault(get("GATEWAYD_OPS_ADDR"), defaultOpsAddr),
		Timeouts: apix.DefaultTimeouts(), LogSalt: []byte(get("GATEWAYD_LOG_SALT")), DrainDelay: defaultDrainDelay,
		ShutdownTimeout: defaultShutdown, MaxSeries: defaultMaxSeries,
	}}
	for name, addr := range map[string]string{"GATEWAYD_LISTEN_ADDR": cfg.shell.Addr, "GATEWAYD_OPS_ADDR": cfg.shell.OpsAddr} {
		host, port, err := net.SplitHostPort(addr)
		_, portErr := strconv.ParseUint(port, 10, 16)
		if err != nil || portErr != nil || !net.ParseIP(host).IsLoopback() {
			return config{}, fmt.Errorf("%s must be loopback IP:port", name)
		}
	}
	if cfg.shell.Addr == cfg.shell.OpsAddr {
		return config{}, errors.New("GATEWAYD_LISTEN_ADDR and GATEWAYD_OPS_ADDR must differ: metrics are never on the API listener")
	}
	if len(cfg.shell.LogSalt) < minLogSaltBytes {
		return config{}, fmt.Errorf("GATEWAYD_LOG_SALT must be at least %d bytes", minLogSaltBytes)
	}
	cfg.firestore = docstore.Config{
		Project: get("LLM_GATEWAY_IDEMPOTENCY_CUSTOMER_PROJECT"), Database: get("FIRESTORE_DATABASE_ID"),
		Emulator: get("FIRESTORE_EMULATOR_HOST"),
	}
	if !projectID.MatchString(cfg.firestore.Project) {
		return config{}, errors.New("LLM_GATEWAY_IDEMPOTENCY_CUSTOMER_PROJECT must be a Google Cloud project ID: it holds the claims and the ledger")
	}
	keyed := strings.ToLower(get("LLM_GATEWAY_IDEMPOTENCY_ENABLED"))
	accounting := strings.ToLower(get("LLM_GATEWAY_ACCOUNTING_ENABLED"))
	attemptsTTL := strings.ToLower(get("LLM_GATEWAY_ATTEMPTS_TTL"))
	if !oneOf(keyed, "", "1", "true", "yes", "on", "0", "false", "no", "off") {
		return config{}, errors.New("invalid LLM_GATEWAY_IDEMPOTENCY_ENABLED")
	}
	if !oneOf(accounting, "", "1", "true", "yes", "0", "false", "no", "off") {
		return config{}, errors.New("invalid LLM_GATEWAY_ACCOUNTING_ENABLED")
	}
	if !oneOf(attemptsTTL, "", "1", "true", "yes", "on", "0", "false", "no", "off", "disabled") {
		return config{}, errors.New("invalid LLM_GATEWAY_ATTEMPTS_TTL")
	}
	cfg.unit = gateway.Config{
		// The OMI_ prefixed token wins; the bare name is the legacy fallback.
		ServiceToken:     orDefault(get("OMI_LLM_GATEWAY_SERVICE_TOKEN"), get("LLM_GATEWAY_SERVICE_TOKEN")),
		AllowedCallers:   rules.AllowedCallers(get("LLM_GATEWAY_ALLOWED_CALLERS")),
		KeyedEnabled:     defaultOn(keyed),
		KeyedEnvironment: get("LLM_GATEWAY_IDEMPOTENCY_ENVIRONMENT"),
		// Python reads "1", "true" or "yes" as on, anything else as off.
		AccountingEnabled: oneOf(accounting, "1", "true", "yes"),
		Lanes:             desktopLanes(), ClientPlatforms: clientPlatforms(), BYOKProviders: byokProviders(), RejectForwardedKeys: true,
	}
	cfg.store = gatewaystore.Config{
		Secret:             orDefault(get("LLM_GATEWAY_IDEMPOTENCY_ENCRYPTION_SECRET"), get("ENCRYPTION_SECRET")),
		Secondary:          get("LLM_GATEWAY_IDEMPOTENCY_SECONDARY_ENCRYPTION_SECRET"),
		Plans:              plans(),
		DisableAttemptsTTL: oneOf(attemptsTTL, "0", "false", "no", "off", "disabled"),
	}
	maxBytes, err := positive("OPENAI_MAX_RESPONSE_BYTES", get("OPENAI_MAX_RESPONSE_BYTES"), gatewayproviders.DefaultMaxResponseBytes)
	if err != nil {
		return config{}, err
	}
	emulator, err := netip.ParseAddrPort(cfg.firestore.Emulator)
	if err != nil || !emulator.Addr().IsLoopback() || emulator.Port() == 0 {
		return config{}, errors.New("FIRESTORE_EMULATOR_HOST must specify a loopback emulator")
	}
	base, err := url.Parse(get("OPENAI_BASE_URL"))
	if err != nil || base.Scheme != "http" || base.User != nil || base.RawQuery != "" || base.Fragment != "" {
		return config{}, errors.New("OPENAI_BASE_URL must specify an HTTP stub")
	}
	stub, err := netip.ParseAddrPort(base.Host)
	if err != nil || !stub.Addr().IsLoopback() || stub.Port() == 0 {
		return config{}, errors.New("OPENAI_BASE_URL must specify a loopback stub with a port")
	}
	cfg.providers = gatewayproviders.Config{MaxResponseBytes: maxBytes, Endpoints: map[string]gatewayproviders.Endpoint{
		"openai": {BaseURL: base.String(), APIKey: get("OPENAI_API_KEY")},
	}}
	return cfg, nil
}

// desktopLanes and clientPlatforms are the closed attribution vocabularies of
// backend/config/desktop_gemini_attribution_generated.py; vocab_test.go fails when they drift.
func desktopLanes() []string {
	return []string{
		"task_extraction", "focus", "dictation", "suggestions", "live_notes", "screen_synthesis", "memory", "insight",
		"goals", "task_dedup", "task_prioritization", "home_suggestions", "embedding",
	}
}

func clientPlatforms() []string { return []string{"macos", "windows", "other", "unknown"} }

// byokProviders are the providers a forwarded key is read for: the ones this binary wires.
func byokProviders() []string { return []string{"openai"} }

// plans is the plan catalog of backend/config/plan_catalog_generated.py; vocab_test.go
// fails when it drifts.
func plans() rules.Plans {
	return rules.Plans{
		Known:   []string{"basic", "unlimited", "architect", "operator", "plus", "unlimited_v2"},
		Aliases: map[string]string{"pro": "architect"},
	}
}

func orDefault(value, fallback string) string {
	if value == "" {
		return fallback
	}
	return value
}

// defaultOn is a kill switch: on unless set to an off word.
func defaultOn(value string) bool {
	return !oneOf(strings.ToLower(value), "0", "false", "no", "off")
}

func oneOf(value string, set ...string) bool {
	return slices.Contains(set, value)
}

func positive(name, value string, fallback int64) (int64, error) {
	if value == "" {
		return fallback, nil
	}
	n, err := strconv.ParseInt(value, 10, 64)
	if err != nil || n <= 0 || n == math.MaxInt64 {
		return 0, fmt.Errorf("%s must be a positive whole number", name)
	}
	return n, nil
}
