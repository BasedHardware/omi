package main

import (
	"bytes"
	"context"
	"errors"
	"log/slog"
	"maps"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"google.golang.org/api/option"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/finalizationdocs"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestWorkerdLeavesFinalizationUnclaimedWithoutServingPorts(t *testing.T) {
	t.Parallel()
	kinds := workerdKinds()
	if len(kinds) != 1 || kinds[0].Name != finalization.Kind || len(workerdHandlers(&finalization.Service{})) != 0 {
		t.Fatal("workerd did not separate declaration from a complete handler")
	}
	cfg, err := readConfig(envLookup(fixtureEnv()), false)
	if err != nil || cfg.summaryRepair || !cfg.deletionsErase() {
		t.Fatalf("default settings: %v %v %v", cfg.summaryRepair, cfg.deletionsErase(), err)
	}
	env := fixtureEnv()
	env["WORKER_SUMMARY_REPAIR_ENABLED"], env["ENRICHMENT_MAX_AGE_HOURS"] = "true", "1.5"
	cfg, err = readConfig(envLookup(env), false)
	if err != nil || !cfg.summaryRepair || cfg.summaryMaxAge != 90*time.Minute {
		t.Fatalf("opt-in summary setting: %v %v %v", cfg.summaryRepair, cfg.summaryMaxAge, err)
	}
}

func TestWorkerdValidatesArchiveAndRetractionComposition(t *testing.T) {
	t.Parallel()
	env := fixtureEnv()
	env["BUCKET_AUDIO_DERIVED"] = "regional-fixture"
	env["WORKER_FINALIZATION_ARCHIVE_ENABLED"] = "true"
	env["BUCKET_PRIVATE_CLOUD_SYNC"] = "private-fixture"
	env["WORKER_MERGE_RETRACTION_ENABLED"] = "true"
	env["WORKER_MERGE_RETRACTION_ORIGIN"] = "https://backend.fixture.test"
	if _, err := readConfig(envLookup(env), false); err == nil {
		t.Fatal("retraction accepted a missing OIDC audience")
	}
	env["LISTEN_FINALIZATION_TASKS_HANDLER_URL"] = "https://backend.fixture.test/v1/conversation-finalization-jobs/run"
	cfg, err := readConfig(envLookup(env), false)
	if err != nil || cfg.privateArchive != "private-fixture" || cfg.derivedArchive != "regional-fixture" ||
		cfg.retractionAudience != env["LISTEN_FINALIZATION_TASKS_HANDLER_URL"] || cfg.deletionsErase() {
		t.Fatalf("adapter config: %v", err)
	}
	env["WORKER_MERGE_RETRACTION_ORIGIN"] = "http://backend.fixture.test"
	if _, insecureErr := readConfig(envLookup(env), false); insecureErr == nil {
		t.Fatal("retraction accepted a plaintext origin")
	}
}

func TestDeletionsThatLeaveAudioStopLateUploadsUntilAPersonClearsIt(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	doc := bench.Raw.Doc("ops_kill_switches/late_rollover_upload")
	start := func(ctx context.Context, quiet bool) error {
		cfg := config{firestoreProject: strings.Split(doc.Path, "/")[1], quietRecovery: quiet, summaryRepair: true}
		runtime, err := openFinalizationRuntime(ctx, ctx, cfg, nil, slog.New(slog.DiscardHandler))
		return errors.Join(err, runtime.close())
	}
	stop := func() map[string]any {
		t.Helper()
		row, err := doc.Get(t.Context())
		if err != nil && status.Code(err) != codes.NotFound {
			t.Fatal(err)
		}
		return row.Data()
	}

	// The rest of the start may fail in a test. Only the stop matters here.
	startAnyway := func(quietRecovery bool) {
		if err := start(t.Context(), quietRecovery); err != nil {
			t.Log(err)
		}
	}
	startAnyway(false)
	if row := stop(); row != nil {
		t.Fatalf("stopped without a reason: %v", row)
	}
	broken, cancel := context.WithCancel(t.Context())
	cancel()
	if err := start(broken, true); err == nil || !strings.Contains(err.Error(), "could not stop late uploads") {
		t.Fatalf("started without its stop: %v", err)
	}
	// Quiet recovery itself refuses to start without an archive. The stop is there before that.
	startAnyway(true)
	first := stop()
	if first["disabled"] != true || first["disabled_by"] != "workerd" || first["disabled_at"] == nil {
		t.Fatalf("no stop: %v", first)
	}
	startAnyway(true)
	startAnyway(false)
	if row := stop(); !maps.Equal(row, first) {
		t.Fatalf("the first stop changed: %v, was %v", row, first)
	}
	if _, err := doc.Set(t.Context(), map[string]any{"disabled": false, "cleared_by": "a person"}); err != nil {
		t.Fatal(err)
	}
	startAnyway(false)
	if row := stop(); row["disabled"] != false {
		t.Fatalf("stopped again without a reason: %v", row)
	}
	startAnyway(true)
	row := stop()
	if row["disabled"] != true || row["disabled_at"] == first["disabled_at"] {
		t.Fatalf("no new stop: %v", row)
	}
	if before, ok := row["before"].(map[string]any); !ok || before["cleared_by"] != "a person" {
		t.Fatalf("the note of the person is gone: %v", row)
	}
}

func TestQuietRecoveryRequiresCompleteRuntime(t *testing.T) {
	t.Parallel()
	env := fixtureEnv()
	env["WORKER_QUIET_RECOVERY_ENABLED"] = "invalid"
	if _, err := readConfig(envLookup(env), false); err == nil {
		t.Fatal("quiet recovery accepted invalid boolean")
	}
	env["WORKER_QUIET_RECOVERY_ENABLED"] = "true"
	if _, err := readConfig(envLookup(env), false); err == nil {
		t.Fatal("quiet recovery accepted a missing private bucket")
	}
	env["BUCKET_PRIVATE_CLOUD_SYNC"] = "private-fixture"
	cfg, err := readConfig(envLookup(env), false)
	if err != nil || !cfg.quietRecovery || cfg.deletionsErase() {
		t.Fatalf("quiet recovery opt-in: %v %v %v", cfg.quietRecovery, cfg.deletionsErase(), err)
	}
	runtime := finalizationRuntime{family: &finalization.Service{}}
	if err := runtime.registerQuietRecovery(false, true, clock.System{}); err != nil || runtime.quiet != nil {
		t.Fatalf("disabled quiet recovery: %v", err)
	}
	if err := runtime.registerQuietRecovery(cfg.quietRecovery, true, clock.System{}); err == nil || runtime.quiet != nil {
		t.Fatal("quiet recovery accepted an incomplete handler")
	}
}

func TestNotesDedupeMatchesPythonKillSwitch(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		value *string
		want  bool
	}{
		{nil, true},
		{new(""), true},
		{new("true"), true},
		{new("on"), true},
		{new("yes"), true},
		{new("1"), true},
		{new("unknown"), true},
		{new(" 0 "), false},
		{new(" FALSE "), false},
		{new("Off"), false},
		{new(" no "), false},
	} {
		env := fixtureEnv()
		if tc.value != nil {
			env["CONVERSATION_LLM_INPUT_DEDUPE_ENABLED"] = *tc.value
		}
		cfg, err := readConfig(envLookup(env), false)
		if err != nil || cfg.notesDedupe != tc.want {
			t.Errorf("notes dedupe for %q = %t, want %t: %v", env["CONVERSATION_LLM_INPUT_DEDUPE_ENABLED"], cfg.notesDedupe, tc.want, err)
		}
	}
}

func TestWorkerdArchiveActivation(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name, archive, quiet, private, derived string
		wantArchive, wantError                 bool
	}{
		{name: "derived bucket alone", derived: "regional"},
		{name: "configured buckets with switches off", archive: "false", quiet: "false", private: "private", derived: "regional"},
		{name: "archive needs private bucket", archive: "true", derived: "regional", wantError: true},
		{name: "quiet recovery needs private bucket", quiet: "true", derived: "regional", wantError: true},
		{name: "archive enabled", archive: "true", private: "private", derived: "regional", wantArchive: true},
		{name: "quiet recovery enables archive", quiet: "true", private: "private", wantArchive: true},
		{name: "invalid archive switch", archive: "invalid", wantError: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			env := fixtureEnv()
			for key, value := range map[string]string{
				"WORKER_FINALIZATION_ARCHIVE_ENABLED": tc.archive,
				"WORKER_QUIET_RECOVERY_ENABLED":       tc.quiet,
				"BUCKET_PRIVATE_CLOUD_SYNC":           tc.private,
				"BUCKET_AUDIO_DERIVED":                tc.derived,
			} {
				if value != "" {
					env[key] = value
				}
			}
			cfg, err := readConfig(envLookup(env), false)
			if (err != nil) != tc.wantError {
				t.Fatalf("archive config error = %v, want error %v", err, tc.wantError)
			}
			if tc.wantError {
				return
			}
			if tc.wantArchive {
				if cfg.privateArchive != tc.private || cfg.derivedArchive != tc.derived {
					t.Fatalf("wrong archive buckets: private=%q derived=%q", cfg.privateArchive, cfg.derivedArchive)
				}
			} else if cfg.privateArchive != "" || cfg.derivedArchive != "" {
				t.Fatal("disabled archive populated bucket configuration")
			}
		})
	}
}

func TestWorkerdMergeRetractionRequiresExplicitOptIn(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name, flag, origin     string
		wantEnabled, wantError bool
	}{
		{name: "existing origin alone", origin: "https://backend.fixture.test"},
		{name: "explicitly disabled", flag: "false", origin: "http://ignored.fixture.test"},
		{name: "enabled with binding", flag: "true", origin: "https://backend.fixture.test", wantEnabled: true},
		{name: "enabled without binding", flag: "true", wantError: true},
		{name: "invalid flag", flag: "invalid", wantError: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			env := fixtureEnv()
			env["WORKER_MERGE_RETRACTION_ORIGIN"] = tc.origin
			env["LISTEN_FINALIZATION_TASKS_OIDC_AUDIENCE"] = "fixture"
			if tc.flag != "" {
				env["WORKER_MERGE_RETRACTION_ENABLED"] = tc.flag
			}
			cfg, err := readConfig(envLookup(env), false)
			if (err != nil) != tc.wantError || (cfg.retractionOrigin != "") != tc.wantEnabled {
				t.Fatalf("retraction origin = %q, config error = %v", cfg.retractionOrigin, err)
			}
		})
	}
}

func TestSyncFinalizationReferenceRequiresPrivateOriginAndKeyedGateway(t *testing.T) {
	t.Parallel()
	env := fixtureEnv()
	env["WORKER_SYNC_FINALIZATION_REFERENCE_ORIGIN"] = "https://backend.fixture.test"
	env["WORKER_SYNC_FINALIZATION_REFERENCE_AUDIENCE"] = "https://backend.fixture.test"
	if _, err := readConfig(envLookup(env), false); err == nil {
		t.Fatal("accepted sync reference without a keyed gateway")
	}
	env["WORKER_FINALIZATION_GATEWAY_ENABLED"] = "true"
	env["OMI_LLM_GATEWAY_URL"] = "https://gateway.fixture.test"
	env["OMI_LLM_GATEWAY_SERVICE_TOKEN"] = "fixture-token"
	cfg, err := readConfig(envLookup(env), false)
	if err != nil || cfg.referenceOrigin == "" {
		t.Fatalf("did not bind configured private reference: %v", err)
	}
	env["WORKER_SYNC_FINALIZATION_REFERENCE_ORIGIN"] = "http://backend.fixture.test"
	if _, err := readConfig(envLookup(env), false); err == nil {
		t.Fatal("accepted plaintext sync reference")
	}
}

func TestRunMaintenanceRecoversTickPanic(t *testing.T) {
	t.Parallel()
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	continued := make(chan struct{})
	var calls int
	go runMaintenance(ctx, 5*time.Millisecond, func() {
		calls++
		if calls == 1 {
			panic("maintenance tick")
		}
		if calls == 2 {
			close(continued)
		}
	})
	select {
	case <-continued:
	case <-time.After(time.Second):
		t.Fatal("a panicked maintenance tick killed the loop")
	}
}

func TestRunMaintenanceTickDoesNotLogPanicValue(t *testing.T) {
	var output bytes.Buffer
	previous := slog.Default()
	slog.SetDefault(slog.New(slog.NewTextHandler(&output, nil)))
	t.Cleanup(func() { slog.SetDefault(previous) })

	const panicValue = "private provider payload"
	runMaintenanceTick(func() { panic(panicValue) })

	logged := output.String()
	if !strings.Contains(logged, `level=ERROR msg="maintenance tick panicked"`) {
		t.Fatalf("missing maintenance error: %q", logged)
	}
	if strings.Contains(logged, panicValue) {
		t.Fatal("maintenance error logged the recovered panic value")
	}
}

func TestObjectLakeHTTPClientPreservesGoogleTransportAndBounds(t *testing.T) {
	t.Parallel()
	base := objectLakeTransport()
	if base.Proxy != nil || base.TLSHandshakeTimeout != 10*time.Second || base.ResponseHeaderTimeout != 15*time.Second {
		t.Fatalf("unexpected transport bounds: %+v", base)
	}
	var gotKey string
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		gotKey = r.URL.Query().Get("key")
		w.WriteHeader(http.StatusOK)
	}))
	t.Cleanup(server.Close)
	client, err := objectLakeHTTPClient(t.Context(), option.WithAPIKey("fixture-key"))
	if err != nil {
		t.Fatalf("objectLakeHTTPClient: %v", err)
	}
	if client.Timeout != 30*time.Second {
		t.Fatalf("Timeout = %s, want 30s", client.Timeout)
	}
	req, err := http.NewRequestWithContext(t.Context(), http.MethodGet, server.URL, nil)
	if err != nil {
		t.Fatal(err)
	}
	resp, err := client.Do(req)
	if err != nil {
		t.Fatalf("Do: %v", err)
	}
	if closeErr := resp.Body.Close(); closeErr != nil {
		t.Fatalf("close body: %v", closeErr)
	}
	if gotKey != "fixture-key" {
		t.Fatalf("key query param = %q, want google transport wrapper to attach credentials/options", gotKey)
	}
}

func TestSyncRegistrationRequiresAtomicFanout(t *testing.T) {
	t.Parallel()
	effects := syntheticEffects{}
	family := &finalization.Service{Queue: &queue.Store{}, Meeting: effects, Effects: effects, Targets: effects, Batch: effects, Integrations: effects, Gateway: &syntheticGateway{}}
	wireFinalizationDocuments(family, finalizationdocs.Store{SyncOnly: true}, nil, true)
	if workerdHandlers(family)[finalization.Kind] != family {
		t.Fatal("sync handler missing")
	}
	family.Documents = struct{ finalization.Documents }{family.Documents}
	if len(workerdHandlers(family)) != 0 {
		t.Fatal("registered sync with ordinary documents")
	}
	family.Documents = finalizationDocuments{}
	if len(workerdHandlers(family)) != 0 {
		t.Fatal("registered sync with atomic writes disabled")
	}
	family.Folded = nil
	family.Documents = struct{ finalization.Documents }{family.Documents}
	if workerdHandlers(family)[finalization.Kind] != family {
		t.Fatal("ordinary handler missing")
	}
}
