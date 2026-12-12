package main

import (
	"bytes"
	"errors"
	"io"
	"log/slog"
	"os/exec"
	"slices"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func quiet() *slog.Logger { return slog.New(slog.NewTextHandler(io.Discard, nil)) }

func envOf(values map[string]string) lookupEnv {
	return func(key string) (string, bool) {
		value, ok := values[key]
		return value, ok
	}
}

// ledgers and invoices are units apid has never heard of.
func ledgersMount(b *builder) (apix.Unit, error) {
	_, _ = b.Env("LEDGERS_BUCKET")
	_, _ = b.Env("LEDGERS_PAGE_LIMIT")
	_, _ = b.Env("LEDGERS_BUCKET") // A key read twice is listed once.
	return apix.Unit{Name: "ledgers", Routes: []apix.Route{
		{Method: "GET", Pattern: "/v1/ledgers/{ledger_id}", Policy: apix.Policy{
			Auth: []apix.AuthClass{apix.AuthAdminKeyUID, apix.AuthFirebaseUser}, Deletion: apix.GateEnforced,
			RateLimit: apix.RateLimit{Name: "ledgers:read"}, Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone,
			Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainBilling,
		}},
		{Method: "POST", Pattern: "/v1/ledgers", Policy: apix.Policy{
			Auth: []apix.AuthClass{apix.AuthFirebaseUser}, Deletion: apix.GateEnforced, Timeout: apix.TimeoutDefault,
			MaxBodyBytes: 4096, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainBilling, Deprecated: true,
		}},
	}}, nil
}

func invoicesMount(b *builder) (apix.Unit, error) {
	_, _ = b.Env("INVOICES_ISSUER")
	if b.Docs != nil || b.Redis != nil || b.Queue != nil {
		return apix.Unit{}, errors.New("a print run opened a dependency")
	}
	return apix.Unit{Name: "invoices"}, nil
}

func TestMountListIsFresh(t *testing.T) {
	t.Parallel()
	// The generator is the one implementation of "which mount files exist": run it, do not
	// re-derive the list here. The test's directory is this package's.
	out, err := exec.CommandContext(t.Context(), "go", "run", "../../tools/mountgen", "-check", ".").CombinedOutput()
	if err != nil {
		t.Fatalf("units_gen.go does not list exactly the mount_*.go files present: %v\n%s", err, out)
	}
}

func TestPrintEnvListsEveryKeyAUnitReads(t *testing.T) {
	t.Parallel()
	var out bytes.Buffer
	b := newBuilder(envOf(nil), quiet())
	list := []mount{{name: "invoices", build: invoicesMount}, {name: "ledgers", build: ledgersMount}}
	if err := printOnly(b, list, &out, true, false); err != nil {
		t.Fatal(err)
	}
	got := strings.Split(strings.TrimSpace(out.String()), "\n")
	for _, want := range []string{
		"apid\tAPID_LISTEN_ADDR", "apid\tFIRESTORE_PROJECT", "apid\tREDIS_DB_HOST", "apid\tAPID_LOG_SALT", "apid\tBYOK_FINGERPRINT_PEPPER",
		"invoices\tINVOICES_ISSUER", "ledgers\tLEDGERS_BUCKET", "ledgers\tLEDGERS_PAGE_LIMIT",
	} {
		if n := strings.Count("\n"+out.String(), "\n"+want+"\n"); n != 1 {
			t.Errorf("%q is listed %d times, want once:\n%s", want, n, out.String())
		}
	}
	if !sortedStrings(got) {
		t.Errorf("the list is not sorted:\n%s", out.String())
	}
	for _, line := range got {
		if unit, _, _ := strings.Cut(line, "\t"); unit != "apid" && unit != "invoices" && unit != "ledgers" {
			t.Errorf("a key is attributed to %q: %s", unit, line)
		}
	}
}

func sortedStrings(lines []string) bool {
	for i := 1; i < len(lines); i++ {
		if lines[i-1] > lines[i] {
			return false
		}
	}
	return true
}

func TestAKeyReadAfterMountingIsTheProcessesOwn(t *testing.T) {
	t.Parallel()
	b := newBuilder(envOf(map[string]string{"LEDGERS_PAGE_LIMIT": "9"}), quiet())
	if _, err := b.mountAll([]mount{{name: "ledgers", build: ledgersMount}}); err != nil {
		t.Fatal(err)
	}
	if value, ok := b.Env("APID_LISTEN_ADDR"); ok || value != "" {
		t.Fatalf("an unset key: %q %v", value, ok)
	}
	if value, ok := b.Env("LEDGERS_PAGE_LIMIT"); !ok || value != "9" {
		t.Fatalf("a set key: %q %v", value, ok)
	}
	lines := strings.Join(b.envLines(), "\n")
	if !strings.Contains(lines, "apid\tAPID_LISTEN_ADDR") || !strings.Contains(lines, "apid\tLEDGERS_PAGE_LIMIT") {
		t.Fatalf("keys read outside a mount function belong to apid:\n%s", lines)
	}
}

func TestPrintRoutesListsEveryMountedRouteWithItsPolicy(t *testing.T) {
	t.Parallel()
	var out bytes.Buffer
	b := newBuilder(envOf(nil), quiet())
	if err := printOnly(b, []mount{{name: "ledgers", build: ledgersMount}}, &out, false, true); err != nil {
		t.Fatal(err)
	}
	const want = "/v1/ledgers\tPOST\tledgers\tauth=firebase_user\tgate=enforced\tlimit=\ttimeout=default_method\tbody=4096\tsurface=first_party_app\tdomain=billing\tdeprecated\n" +
		"/v1/ledgers/{ledger_id}\tGET\tledgers\tauth=admin_key_uid,firebase_user\tgate=enforced\tlimit=ledgers:read\ttimeout=default_method\tbody=-1\tsurface=first_party_app\tdomain=billing\n"
	if out.String() != want {
		t.Fatalf("routes:\n%s\nwant:\n%s", out.String(), want)
	}
}

func TestAPrintRunNeedsNoEnvironmentAndOpensNothing(t *testing.T) {
	t.Parallel()
	var out bytes.Buffer
	// The real entry point with the real (generated) list and an empty environment.
	if err := run(t.Context(), []string{"-print-env", "-print-routes"}, envOf(nil), &out, quiet()); err != nil {
		t.Fatalf("print run: %v\n%s", err, out.String())
	}
	for _, key := range []string{"FIRESTORE_PROJECT", "ACCOUNT_CUTOVER_ENFORCEMENT", "DIRECTORY_ROUTING_MODE"} {
		if !strings.Contains(out.String(), "apid\t"+key+"\n") {
			t.Errorf("the process key %s is missing:\n%s", key, out.String())
		}
	}
	b := newBuilder(envOf(nil), quiet())
	if err := printOnly(b, []mount{{name: "invoices", build: invoicesMount}}, io.Discard, true, true); err != nil {
		t.Fatalf("a mount function saw an open dependency or failed: %v", err)
	}
}

func TestAUnitThatDoesNotMountIsReportedAndTheOthersStillPrint(t *testing.T) {
	t.Parallel()
	var out bytes.Buffer
	b := newBuilder(envOf(nil), quiet())
	broken := func(b *builder) (apix.Unit, error) {
		_, _ = b.Env("PAYOUTS_ACCOUNT")
		return apix.Unit{}, errors.New("PAYOUTS_ACCOUNT is required")
	}
	list := []mount{{name: "ledgers", build: ledgersMount}, {name: "payouts", build: broken}}
	err := printOnly(b, list, &out, true, false)
	if err == nil || !strings.Contains(err.Error(), "mount_payouts.go: PAYOUTS_ACCOUNT is required") ||
		!strings.Contains(err.Error(), "may be incomplete") {
		t.Fatalf("a failed mount must fail the run and name the file: %v", err)
	}
	for _, want := range []string{"ledgers\tLEDGERS_BUCKET\n", "payouts\tPAYOUTS_ACCOUNT\n"} {
		if !strings.Contains(out.String(), want) {
			t.Errorf("%q was not printed before the failure was reported:\n%s", want, out.String())
		}
	}
}

func TestUnitsMountOnceEachUnderDistinctNames(t *testing.T) {
	t.Parallel()
	b := newBuilder(envOf(nil), quiet())
	nameless := func(*builder) (apix.Unit, error) { return apix.Unit{}, nil }
	units, err := b.mountAll([]mount{
		{name: "ledgers", build: ledgersMount}, {name: "ledgerscopy", build: ledgersMount}, {name: "nameless", build: nameless},
	})
	if len(units) != 1 || units[0].unit.Name != "ledgers" || units[0].file != "ledgers" {
		t.Fatalf("mounted: %+v", units)
	}
	if err == nil || !strings.Contains(err.Error(), `mount_ledgerscopy.go: unit "ledgers" is already mounted by mount_ledgers.go`) ||
		!strings.Contains(err.Error(), "mount_nameless.go: the unit has no name") {
		t.Fatalf("refusals: %v", err)
	}
}

func TestUsage(t *testing.T) {
	t.Parallel()
	for _, args := range [][]string{{"serve"}, {"-nope"}, {"-print-env", "extra"}} {
		if err := run(t.Context(), args, envOf(nil), io.Discard, quiet()); err == nil || !strings.Contains(err.Error(), "usage") {
			t.Errorf("%v: %v", args, err)
		}
	}
	// With no flag apid serves, which needs its configuration.
	if err := run(t.Context(), nil, envOf(nil), io.Discard, quiet()); err == nil || strings.Contains(err.Error(), "usage") {
		t.Errorf("serving with no environment: %v", err)
	}
}

func validEnv() map[string]string {
	return map[string]string{
		"FIRESTORE_PROJECT": "demo-apid-test", "FIRESTORE_EMULATOR_HOST": "127.0.0.1:8085",
		"REDIS_DB_HOST": "127.0.0.1", "APID_LOG_SALT": "0123456789abcdef",
	}
}

func TestApidBindsLoopbackUnlessConfigured(t *testing.T) {
	t.Parallel()
	cfg, err := readConfig(envOf(validEnv()))
	if err != nil {
		t.Fatal(err)
	}
	if cfg.shell.Addr != "127.0.0.1:8080" || cfg.shell.OpsAddr != "127.0.0.1:9090" {
		t.Fatalf("default listeners: %q %q", cfg.shell.Addr, cfg.shell.OpsAddr)
	}
	if cfg.redis.Addr != "127.0.0.1:6379" || cfg.redis.Username != "default" || cfg.firebaseProject != "demo-apid-test" ||
		cfg.firestore.Emulator != "127.0.0.1:8085" || cfg.shell.ShutdownTimeout != defaultShutdown ||
		cfg.shell.MaxSeries != defaultMaxSeries || len(cfg.shell.Timeouts) == 0 {
		t.Fatalf("defaults: %+v", cfg)
	}
	env := validEnv()
	env["APID_LISTEN_ADDR"], env["APID_OPS_ADDR"] = ":8443", "10.0.0.7:9100"
	env["CORS_ALLOWED_ORIGINS"], env["SHUTDOWN_SECONDS"], env["FIREBASE_PROJECT_ID"] = " https://a.example , ,https://b.example", "45", "demo-auth-proj"
	cfg, err = readConfig(envOf(env))
	if err != nil {
		t.Fatal(err)
	}
	if cfg.shell.Addr != ":8443" || cfg.shell.OpsAddr != "10.0.0.7:9100" || cfg.firebaseProject != "demo-auth-proj" ||
		strings.Join(cfg.shell.CORSAllowedOrigins, "|") != "https://a.example|https://b.example" ||
		cfg.shell.ShutdownTimeout.Seconds() != 45 {
		t.Fatalf("configured: %+v", cfg)
	}
}

func TestConfigRefusesWhatWouldServeWrongly(t *testing.T) {
	t.Parallel()
	for name, tc := range map[string]struct {
		key, value, want string
	}{
		"no project":                         {"FIRESTORE_PROJECT", "", "FIRESTORE_PROJECT"},
		"a project that is not an id":        {"FIRESTORE_PROJECT", "Not A Project", "FIRESTORE_PROJECT"},
		"a named database outside prod":      {"FIRESTORE_DATABASE_ID", "omi-uc1", "unsupported database"},
		"an unlisted database":               {"FIRESTORE_DATABASE_ID", "scratch", "unsupported database"},
		"no redis":                           {"REDIS_DB_HOST", "", "REDIS_DB_HOST"},
		"a short log salt":                   {"APID_LOG_SALT", "short", "APID_LOG_SALT"},
		"metrics on the API listener":        {"APID_OPS_ADDR", "127.0.0.1:8080", "must differ"},
		"a listener that is not host:port":   {"APID_LISTEN_ADDR", "localhost", "APID_LISTEN_ADDR must be host:port"},
		"a shutdown that is not a number":    {"SHUTDOWN_SECONDS", "soon", "SHUTDOWN_SECONDS"},
		"a shutdown of zero":                 {"SHUTDOWN_SECONDS", "0", "SHUTDOWN_SECONDS"},
		"a rate boost of zero":               {"RATE_LIMIT_BOOST", "0", "RATE_LIMIT_BOOST"},
		"a non-finite rate boost":            {"RATE_LIMIT_BOOST", "NaN", "RATE_LIMIT_BOOST"},
		"a series budget of zero":            {"APID_MAX_SERIES", "0", "APID_MAX_SERIES"},
		"too many trusted proxies":           {"APID_TRUSTED_PROXY_HOPS", "40", "APID_TRUSTED_PROXY_HOPS"},
		"a firebase project that is not one": {"FIREBASE_PROJECT_ID", "x", "FIREBASE_PROJECT_ID"},
		"a flag project that is not an id":   {"OMI_FLAGS_FIRESTORE_PROJECT", "Not A Project", "OMI_FLAGS_FIRESTORE_PROJECT"},
		"a flag database with no project":    {"OMI_FLAGS_FIRESTORE_DATABASE", "omi-flags", "without OMI_FLAGS_FIRESTORE_PROJECT"},
	} {
		env := validEnv()
		env[tc.key] = tc.value
		if _, err := readConfig(envOf(env)); err == nil || !strings.Contains(err.Error(), tc.want) {
			t.Errorf("%s: %v, want an error naming %q", name, err, tc.want)
		}
	}
	// The production project needs a named database unless it is the emulator.
	prod := validEnv()
	prod["FIRESTORE_PROJECT"] = prodFirestoreProject
	delete(prod, "FIRESTORE_EMULATOR_HOST")
	if _, err := readConfig(envOf(prod)); err == nil || !strings.Contains(err.Error(), "must name a listed production database") {
		t.Errorf("production with the default database: %v", err)
	}
	prod["FIRESTORE_DATABASE_ID"] = "omi-uc1"
	if cfg, err := readConfig(envOf(prod)); err != nil || cfg.firestore.Database != "omi-uc1" {
		t.Errorf("production with its named database: %+v %v", cfg.firestore, err)
	}
}

func TestTheFlagDatabaseIsOptionalAndNeverTheProductionDefault(t *testing.T) {
	t.Parallel()
	cfg, err := readConfig(envOf(validEnv()))
	if err != nil || cfg.hasFlagStore {
		t.Fatalf("no flag project means no flag store: %+v %v", cfg.flagStore, err)
	}
	env := validEnv()
	env["OMI_FLAGS_FIRESTORE_PROJECT"] = "demo-flags-test"
	cfg, err = readConfig(envOf(env))
	if err != nil || !cfg.hasFlagStore || cfg.flagStore.Project != "demo-flags-test" || cfg.flagStore.Database != "" ||
		cfg.flagStore.Emulator != "127.0.0.1:8085" {
		t.Fatalf("a flag project with the default database, on the emulator: %+v %v", cfg.flagStore, err)
	}
	env["OMI_FLAGS_FIRESTORE_DATABASE"] = "omi-flags"
	if cfg, err = readConfig(envOf(env)); err != nil || cfg.flagStore.Database != "omi-flags" {
		t.Fatalf("a named flag database: %+v %v", cfg.flagStore, err)
	}
	env["OMI_FLAGS_FIRESTORE_DATABASE"] = "Not/A/Database"
	if _, err = readConfig(envOf(env)); err == nil || !strings.Contains(err.Error(), "OMI_FLAGS_FIRESTORE_DATABASE") {
		t.Fatalf("a flag database that is not an id: %v", err)
	}
	prod := validEnv()
	delete(prod, "FIRESTORE_EMULATOR_HOST")
	prod["FIRESTORE_PROJECT"], prod["FIRESTORE_DATABASE_ID"] = prodFirestoreProject, "omi-uc1"
	prod["OMI_FLAGS_FIRESTORE_PROJECT"] = prodFirestoreProject
	if _, err = readConfig(envOf(prod)); err == nil || !strings.Contains(err.Error(), "must name the flag database") {
		t.Fatalf("the production project's default database as the flag store: %v", err)
	}
	prod["OMI_FLAGS_FIRESTORE_DATABASE"] = "(default)"
	if _, err = readConfig(envOf(prod)); err == nil || !strings.Contains(err.Error(), "must name the flag database") {
		t.Fatalf("the production default database by name: %v", err)
	}
	prod["OMI_FLAGS_FIRESTORE_DATABASE"] = "omi-flags"
	if cfg, err = readConfig(envOf(prod)); err != nil || cfg.flagStore.Database != "omi-flags" {
		t.Fatalf("production with a named flag database: %+v %v", cfg.flagStore, err)
	}
}

func TestUnfencedStartupFlags(t *testing.T) {
	t.Parallel()
	const cutover = "ACCOUNT_CUTOVER_ENFORCEMENT"
	const directory = "DIRECTORY_ROUTING_MODE"
	route := apix.Route{Method: "GET", Pattern: "/test", Policy: apix.Policy{Auth: []apix.AuthClass{apix.AuthFirebaseUser}}}
	units := []mounted{{unit: apix.Unit{Routes: []apix.Route{route}}}}
	for _, test := range []struct {
		key, value string
		refuse     bool
	}{
		{},
		{cutover, "", false},
		{cutover, "off", false},
		{cutover, "0", false},
		{cutover, "false", false},
		{cutover, "no", false},
		{cutover, "on", true},
		{cutover, "unexpected", true},
		{directory, "off", false},
		{directory, "", true},
		{directory, "OFF", true},
		{directory, "shadow", true},
		{directory, "unexpected", true},
	} {
		env := validEnv()
		if test.key != "" {
			env[test.key] = test.value
		}
		cfg, err := readConfig(envOf(env))
		if err != nil {
			t.Fatalf("readConfig: %v", err)
		}
		err = refuseUnfencedCutover(cfg, units)
		if test.refuse && (err == nil || !strings.Contains(err.Error(), test.key)) {
			t.Errorf("%s=%q: expected startup refusal, got %v", test.key, test.value, err)
		}
		if !test.refuse && err != nil {
			t.Errorf("%s=%q: startup refused: %v", test.key, test.value, err)
		}
	}
}

func TestCutoverEnforcementRefusesEachTenantCapableAuthClass(t *testing.T) {
	t.Parallel()
	for _, class := range apix.AuthClasses() {
		route := apix.Route{Method: "GET", Pattern: "/test", Policy: apix.Policy{Auth: []apix.AuthClass{class}}}
		err := refuseUnfencedCutover(config{cutoverEnforced: true}, []mounted{{unit: apix.Unit{Routes: []apix.Route{route}}}})
		switch class {
		case apix.AuthNone, apix.AuthInternalOIDC, apix.AuthAdminKey:
			if err != nil {
				t.Errorf("%s refused: %v", class, err)
			}
		case apix.AuthFirebaseUser, apix.AuthAdminKeyUID, apix.AuthDevAPIKey, apix.AuthMCPKey,
			apix.AuthMCPOAuth, apix.AuthSupportCaller, apix.AuthSignedToken:
			if err == nil {
				t.Errorf("%s allowed during cutover", class)
			}
		}
	}
}

func TestRoundTenUnitsMountTogether(t *testing.T) {
	t.Parallel()
	b := newBuilder(envOf(nil), quiet())
	var list []mount
	for _, m := range mounts() {
		if oneOf(m.name, "entitlements", "phonecalls", "review", "stagedtasks", "usercontent", "workstreams") {
			list = append(list, m)
		}
	}
	units, err := b.mountAll(list)
	if err != nil {
		t.Fatal(err)
	}
	if len(units) != 6 {
		t.Fatalf("mounted %d Round 10 units, want 6", len(units))
	}
	kit, err := apitest.Mount(units[0].unit, apitest.Deps{
		Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, MaxSeries: defaultMaxSeries,
	})
	if err != nil {
		t.Fatal(err)
	}
	for _, m := range units[1:] {
		if err := kit.Server.Mount(m.unit); err != nil {
			t.Error(err)
		}
	}
}

func TestBYOKPepperIsOpaqueAndOnlyValidatedWhenServing(t *testing.T) {
	t.Parallel()
	const invalid = "\xff"
	b := newBuilder(envOf(map[string]string{"BYOK_FINGERPRINT_PEPPER": invalid}), quiet())
	if got := readRaw(b.Env).byokPepper; got != invalid {
		t.Fatal("readRaw altered the pepper")
	}
	var out bytes.Buffer
	list := []mount{{name: "invoices", build: invoicesMount}, {name: "ledgers", build: ledgersMount}}
	if err := printOnly(b, list, &out, true, true); err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(out.String(), "apid\tBYOK_FINGERPRINT_PEPPER\n") ||
		!strings.Contains(out.String(), "/v1/ledgers") {
		t.Fatalf("print result omits the key or routes: %s", out.String())
	}
	registry := prometheus.NewRegistry()
	b.Metrics = registry
	if _, err := newServer(config{byokPepper: invalid}, b, registry); err == nil ||
		!strings.Contains(err.Error(), "auth fences: byok: fingerprint pepper must be valid UTF-8") {
		t.Fatalf("startup accepted invalid pepper or refused for a different reason: %v", err)
	}
}

func TestWaveFourMountsAreLocalStagingOnly(t *testing.T) {
	t.Parallel()
	var ordinary, staging []string
	for _, m := range servingMounts(config{}) {
		ordinary = append(ordinary, m.name)
	}
	cfg := config{}
	cfg.firestore.Project = "demo-round-twelve"
	cfg.firestore.Emulator = "127.0.0.1:8080"
	for _, m := range servingMounts(cfg) {
		staging = append(staging, m.name)
	}
	for _, name := range []string{"developer", "integrations", "taskintegrations", "insights", "chatsessions", "screenframes"} {
		if slices.Contains(ordinary, name) || !slices.Contains(staging, name) {
			t.Errorf("%s must mount only for local demo staging", name)
		}
	}
	if slices.Contains(staging, "payments") || slices.Contains(ordinary, "payments") {
		t.Error("payments requires the isolated parity shell")
	}
	if slices.Contains(staging, "supportadmin") || slices.Contains(ordinary, "supportadmin") {
		t.Error("supportadmin requires the isolated parity shell")
	}
}
