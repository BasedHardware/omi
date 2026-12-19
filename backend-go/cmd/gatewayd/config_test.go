package main

import (
	"bytes"
	"context"
	"log/slog"
	"os"
	"regexp"
	"strings"
	"testing"
)

func env(values map[string]string) lookupEnv {
	return func(key string) (string, bool) {
		value, ok := values[key]
		return value, ok
	}
}

func validEnv() map[string]string {
	return map[string]string{
		"OPENAI_BASE_URL": "http://127.0.0.1:12345/v1", "FIRESTORE_EMULATOR_HOST": "127.0.0.1:18088",
		"GATEWAYD_LOG_SALT": "0123456789abcdef", "LLM_GATEWAY_IDEMPOTENCY_CUSTOMER_PROJECT": "demo-gatewayd",
		"OMI_LLM_GATEWAY_SERVICE_TOKEN": " primary-token ", "LLM_GATEWAY_SERVICE_TOKEN": "legacy-token",
		"ENCRYPTION_SECRET": "synthetic-fallback-secret-0123456789abcdef", "LLM_GATEWAY_IDEMPOTENCY_ENVIRONMENT": "local",
	}
}

func TestConfigFollowsPythonsPrecedenceAndDefaults(t *testing.T) {
	t.Parallel()
	cfg, err := readConfig(env(validEnv()))
	if err != nil {
		t.Fatal(err)
	}
	if cfg.unit.ServiceToken != "primary-token" {
		t.Errorf("the OMI_ prefixed token must win: %q", cfg.unit.ServiceToken)
	}
	if got := strings.Join(cfg.unit.AllowedCallers, ","); got != "backend,pusher" {
		t.Errorf("default callers: %s", got)
	}
	if !cfg.unit.KeyedEnabled || cfg.unit.AccountingEnabled {
		t.Errorf("idempotency is on unless switched off and accounting is off unless switched on: %+v", cfg.unit)
	}
	if cfg.store.Secret != "synthetic-fallback-secret-0123456789abcdef" {
		t.Error("ENCRYPTION_SECRET is the fallback for the idempotency secret")
	}
	if cfg.store.DisableAttemptsTTL {
		t.Error("attempts TTL must be on by default")
	}
	if cfg.providers.Endpoints["openai"].BaseURL != validEnv()["OPENAI_BASE_URL"] {
		t.Errorf("provider base: %+v", cfg.providers.Endpoints)
	}
	values := validEnv()
	values["LLM_GATEWAY_IDEMPOTENCY_ENABLED"], values["LLM_GATEWAY_ACCOUNTING_ENABLED"] = "false", "yes"
	values["LLM_GATEWAY_ATTEMPTS_TTL"] = "disabled"
	delete(values, "OMI_LLM_GATEWAY_SERVICE_TOKEN")
	cfg, err = readConfig(env(values))
	if err != nil || cfg.unit.KeyedEnabled || !cfg.unit.AccountingEnabled || !cfg.store.DisableAttemptsTTL || cfg.unit.ServiceToken != "legacy-token" {
		t.Fatalf("switches and the legacy token: %+v %+v %v", cfg.unit, cfg.store, err)
	}
}

func TestConfigRefusesWhatWouldServeUnsafely(t *testing.T) {
	t.Parallel()
	cases := map[string]func(map[string]string){
		"missing stub":                     func(v map[string]string) { delete(v, "OPENAI_BASE_URL") },
		"remote provider":                  func(v map[string]string) { v["OPENAI_BASE_URL"] = "http://192.0.2.1:12345/v1" },
		"missing emulator":                 func(v map[string]string) { delete(v, "FIRESTORE_EMULATOR_HOST") },
		"external listener":                func(v map[string]string) { v["GATEWAYD_LISTEN_ADDR"] = "0.0.0.0:9000" },
		"a short log salt":                 func(v map[string]string) { v["GATEWAYD_LOG_SALT"] = "short" },
		"no Firestore project":             func(v map[string]string) { delete(v, "LLM_GATEWAY_IDEMPOTENCY_CUSTOMER_PROJECT") },
		"metrics on the API listener":      func(v map[string]string) { v["GATEWAYD_OPS_ADDR"] = defaultListenAddr },
		"a listener that is not host:port": func(v map[string]string) { v["GATEWAYD_LISTEN_ADDR"] = "localhost" },
		"a response bound that is not a number": func(v map[string]string) {
			v["OPENAI_MAX_RESPONSE_BYTES"] = "many"
		},
	}
	for name, edit := range cases {
		values := validEnv()
		edit(values)
		if _, err := readConfig(env(values)); err == nil {
			t.Errorf("%s was accepted", name)
		}
	}
}

func TestPrintEnvListsEveryKeyAndABadFlagIsRefused(t *testing.T) {
	t.Parallel()
	var out bytes.Buffer
	logger := slog.New(slog.DiscardHandler)
	if err := run(context.Background(), []string{"-print-env"}, env(nil), &out, logger); err != nil {
		t.Fatal(err)
	}
	if got := strings.Fields(out.String()); strings.Contains(out.String(), "METRICS_SECRET") || len(got) != len(envKeys()) || got[0] != "GATEWAYD_LISTEN_ADDR" {
		t.Fatalf("print-env: %v", got)
	}
	if err := run(context.Background(), []string{"-nope"}, env(nil), &out, logger); err == nil {
		t.Fatal("an unknown flag was accepted")
	}
	if err := run(context.Background(), nil, env(nil), &out, logger); err == nil {
		t.Fatal("an empty environment started the server")
	}
}

// The closed vocabularies are copied from generated Python. These checks fail when the
// Python side changes, so the copy can not drift silently.
func TestCopiedVocabulariesMatchTheGeneratedPythonFiles(t *testing.T) {
	t.Parallel()
	attribution, err := os.ReadFile("../../../backend/config/desktop_gemini_attribution_generated.py")
	if err != nil {
		t.Fatal(err)
	}
	block := regexp.MustCompile(`(?s)GEMINI_LANE_WIRE_VALUES[^{]*\{(.*?)\}`).FindSubmatch(attribution)
	if block == nil {
		t.Fatal("the lane table moved")
	}
	var wire []string
	for _, m := range regexp.MustCompile(`'[A-Za-z]+': '([a-z_]+)'`).FindAllSubmatch(block[1], -1) {
		wire = append(wire, string(m[1]))
	}
	if strings.Join(wire, ",") != strings.Join(desktopLanes(), ",") {
		t.Errorf("desktop lanes drifted:\n python %v\n go     %v", wire, desktopLanes())
	}
	platforms := regexp.MustCompile(`GEMINI_CLIENT_PLATFORMS[^{]*\{([^}]*)\}`).FindSubmatch(attribution)
	if platforms == nil || strings.Join(regexp.MustCompile(`[a-z]+`).FindAllString(string(platforms[1]), -1), ",") != strings.Join(clientPlatforms(), ",") {
		t.Errorf("client platforms drifted: %s", platforms)
	}
	catalog, err := os.ReadFile("../../../backend/config/plan_catalog_generated.py")
	if err != nil {
		t.Fatal(err)
	}
	enum := regexp.MustCompile(`(?s)class PlanType\(str, Enum\):(.*?)\n\n`).FindSubmatch(catalog)
	if enum == nil {
		t.Fatal("the plan enum moved")
	}
	var known []string
	for _, m := range regexp.MustCompile(`(?m)^\s+[a-z0-9_]+ = '([a-z0-9_]+)'`).FindAllSubmatch(enum[1], -1) {
		known = append(known, string(m[1]))
	}
	if strings.Join(known, ",") != strings.Join(plans().Known, ",") {
		t.Errorf("plans drifted:\n python %v\n go     %v", known, plans().Known)
	}
	if !bytes.Contains(catalog, []byte("'pro': PlanType.architect")) || len(plans().Aliases) != 1 {
		t.Error("plan aliases drifted")
	}
}

func TestConfigRejectsMalformedSwitchesAndBounds(t *testing.T) {
	for key, value := range map[string]string{"LLM_GATEWAY_ACCOUNTING_ENABLED": "ture", "LLM_GATEWAY_IDEMPOTENCY_ENABLED": "flase", "LLM_GATEWAY_ATTEMPTS_TTL": "flase", "GATEWAYD_OPS_ADDR": "localhost:65536", "OPENAI_MAX_RESPONSE_BYTES": "9223372036854775807"} {
		values := validEnv()
		values[key] = value
		if _, err := readConfig(env(values)); err == nil {
			t.Errorf("accepted %s", key)
		}
	}
}
