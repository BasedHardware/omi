package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"net/http"
	"os"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
	"google.golang.org/api/googleapi"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	preflightEdgeKey  = "synthetic-edge-key-0123456789abcdef-SECRET"
	preflightModulate = "synthetic-modulate-key-SECRET"
	preflightSoniox   = "synthetic-soniox-key-SECRET"
)

// preflightFullEnv turns on every surface preflight knows: erase, intake, the session
// runtime, its summary queue and both vendors.
func preflightFullEnv() map[string]string {
	env := fixtureEnv()
	maps.Copy(env, map[string]string{
		"ERASE_PORT": "9443", "ERASE_AUDIENCE": "synthetic-worker", "ERASE_CALLER_SUBJECT": "123456",
		"ERASE_TLS_CERT": "/tls/erase.crt", "ERASE_TLS_KEY": "/tls/erase.key",
		"ERASE_FIRESTORE_PROJECT": "demo-marker-data", "ERASE_FIRESTORE_DATABASE": "(default)",
		"INTAKE_PORT": "10443", "INTAKE_TLS_CERT": "/tls/intake.crt", "INTAKE_TLS_KEY": "/tls/intake.key",
		"GO_BATCH_SESSION_EDGE_KEY":        preflightEdgeKey,
		"GO_BATCH_SESSION_BUCKET":          "synthetic-staging",
		"GO_BATCH_SESSION_NAMESPACE":       "batch_pipeline_dev",
		"GO_BATCH_COMPUTE_AUDIENCE":        "https://workerd-intake.example.test",
		"GO_BATCH_COMPUTE_SUBJECT":         "123456",
		"GO_BATCH_SESSION_SUMMARY_QUEUE":   "projects/demo/locations/us-central1/queues/session-summary",
		"GO_BATCH_SESSION_SUMMARY_HANDLER": "https://summary.example.test/handler",
		"GO_BATCH_SESSION_SUMMARY_INVOKER": "invoker@demo.iam.gserviceaccount.com",
		"MODULATE_API_KEY":                 preflightModulate,
		"SONIOX_API_KEY":                   preflightSoniox,
	})
	return env
}

type probeCall struct {
	check string
	args  []string
}

// fakeProbes records each call and returns the error configured for that probe.
type fakeProbes struct {
	mu     sync.Mutex
	calls  []probeCall
	errs   map[string]error
	blocks map[string]bool
}

func (f *fakeProbes) hit(ctx context.Context, name string, args ...string) error {
	f.mu.Lock()
	f.calls = append(f.calls, probeCall{name, args})
	err, block := f.errs[name], f.blocks[name]
	f.mu.Unlock()
	if block {
		<-ctx.Done()
		return ctx.Err()
	}
	return err
}

func (f *fakeProbes) called(name string) []probeCall {
	f.mu.Lock()
	defer f.mu.Unlock()
	var out []probeCall
	for _, call := range f.calls {
		if call.check == name {
			out = append(out, call)
		}
	}
	return out
}

func (f *fakeProbes) probes() preflightProbes {
	return preflightProbes{
		queueSchema: func(ctx context.Context, cfg config) error { return f.hit(ctx, "queue", cfg.databaseURL) },
		sessionSchema: func(ctx context.Context, url string) error {
			return f.hit(ctx, "session", url)
		},
		credentials: func(ctx context.Context) error { return f.hit(ctx, "credentials") },
		marker: func(ctx context.Context, project, database string) error {
			return f.hit(ctx, "marker:"+project, project, database)
		},
		staging: func(ctx context.Context, bucket, prefix string) error {
			return f.hit(ctx, "staging", bucket, prefix)
		},
		summaryQueue: func(ctx context.Context, name string) error { return f.hit(ctx, "tasks", name) },
		keyPair: func(cert, key string) error {
			return f.hit(context.Background(), "tls:"+cert, cert, key)
		},
		probeTimeout: 200 * time.Millisecond, overallTimeout: 2 * time.Second,
	}
}

func runFakePreflight(t *testing.T, env map[string]string, fake *fakeProbes) (preflightReport, string, error) {
	t.Helper()
	var out bytes.Buffer
	err := runPreflight(t.Context(), envLookup(env), &out, fake.probes())
	var report preflightReport
	if decodeErr := json.Unmarshal(out.Bytes(), &report); decodeErr != nil {
		t.Fatalf("report is not JSON: %v", decodeErr)
	}
	return report, out.String(), err
}

func checkOf(t *testing.T, report preflightReport, name checkName) checkResult {
	t.Helper()
	for _, check := range report.Checks {
		if check.Check == name {
			return check
		}
	}
	t.Fatalf("report has no %s check", name)
	return checkResult{}
}

func TestPreflightSkipsSurfacesTheEnvironmentLeavesOff(t *testing.T) {
	t.Parallel()
	env := fixtureEnv()
	env["FIRESTORE_EMULATOR_HOST"] = "127.0.0.1:8681"
	fake := &fakeProbes{}
	report, _, err := runFakePreflight(t, env, fake)
	if err != nil || report.Verdict != verdictPass || report.Version != 1 {
		t.Fatalf("verdict %s, err %v", report.Verdict, err)
	}
	want := []checkResult{
		{checkConfig, statusOK, causeNone},
		{checkQueueSchema, statusOK, causeNone},
		{checkSessionSchema, statusSkipped, causeDisabled},
		{checkGCPCredentials, statusSkipped, causeDisabled},
		{checkEraseMarker, statusSkipped, causeDisabled},
		{checkSessionMarker, statusSkipped, causeDisabled},
		{checkSessionStaging, statusSkipped, causeDisabled},
		{checkSummaryQueue, statusSkipped, causeDisabled},
		{checkModulateKey, statusSkipped, causeDisabled},
		{checkSonioxKey, statusSkipped, causeDisabled},
		{checkEraseTLS, statusSkipped, causeDisabled},
		{checkIntakeTLS, statusSkipped, causeDisabled},
	}
	if !slices.Equal(report.Checks, want) {
		t.Fatalf("checks = %+v", report.Checks)
	}
	if len(fake.calls) != 1 {
		t.Fatalf("inactive surfaces were probed: %+v", fake.calls)
	}
}

func TestPreflightRequiresCredentialsOnRealFirestore(t *testing.T) {
	t.Parallel()
	fake := &fakeProbes{}
	report, _, err := runFakePreflight(t, fixtureEnv(), fake)
	if err != nil || checkOf(t, report, checkGCPCredentials).Status != statusOK || len(fake.called("credentials")) != 1 {
		t.Fatalf("credentials were not probed against real Firestore: %+v, %v", report, err)
	}
}

func TestPreflightProbesEveryConfiguredSurface(t *testing.T) {
	t.Parallel()
	fake := &fakeProbes{}
	report, _, err := runFakePreflight(t, preflightFullEnv(), fake)
	if err != nil || report.Verdict != verdictPass {
		t.Fatalf("verdict %s, err %v", report.Verdict, err)
	}
	for _, check := range report.Checks {
		if check.Status != statusOK || check.Cause != causeNone {
			t.Fatalf("check %s = %s/%s", check.Check, check.Status, check.Cause)
		}
	}
	expect := map[string][]string{
		"marker:demo-marker-data": {"demo-marker-data", "(default)"},
		"marker:demo-workerd":     {"demo-workerd", ""},
		"staging":                 {"synthetic-staging", "batch-pipeline/batch_pipeline_dev/session-staging/owners/"},
		"tasks":                   {"projects/demo/locations/us-central1/queues/session-summary"},
		"tls:/tls/erase.crt":      {"/tls/erase.crt", "/tls/erase.key"},
		"tls:/tls/intake.crt":     {"/tls/intake.crt", "/tls/intake.key"},
	}
	for name, args := range expect {
		calls := fake.called(name)
		if len(calls) != 1 || !slices.Equal(calls[0].args, args) {
			t.Fatalf("%s calls = %+v, want args %v", name, calls, args)
		}
	}
}

func TestPreflightReportsClosedCausesAndExitsNonzero(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name    string
		probe   string
		err     error
		check   checkName
		status  checkStatus
		cause   checkCause
		verdict preflightVerdict
	}{
		{"missing workload identity", "credentials", errors.Join(errProbeCredentials, errors.New("metadata: 404")),
			checkGCPCredentials, statusFailed, causeMissingCredentials, verdictFail},
		{"erase marker 403", "marker:demo-marker-data", &docstore.CallError{Kind: docstore.KindRejected, Code: "PermissionDenied"},
			checkEraseMarker, statusFailed, causePermissionDenied, verdictFail},
		{"session marker unauthenticated", "marker:demo-workerd", &docstore.CallError{Kind: docstore.KindRejected, Code: "Unauthenticated"},
			checkSessionMarker, statusFailed, causeMissingCredentials, verdictFail},
		{"session marker missing database", "marker:demo-workerd", &docstore.CallError{Kind: docstore.KindRejected, Code: "NotFound"},
			checkSessionMarker, statusFailed, causeNotFound, verdictFail},
		{"firestore unavailable", "marker:demo-workerd", &docstore.CallError{Kind: docstore.KindTransient, Code: "Unavailable"},
			checkSessionMarker, statusUnverified, causeUnavailable, verdictUnverified},
		{"staging 403", "staging", &googleapi.Error{Code: http.StatusForbidden},
			checkSessionStaging, statusFailed, causePermissionDenied, verdictFail},
		{"staging bucket missing", "staging", &googleapi.Error{Code: http.StatusNotFound},
			checkSessionStaging, statusFailed, causeNotFound, verdictFail},
		{"staging 503", "staging", &googleapi.Error{Code: http.StatusServiceUnavailable},
			checkSessionStaging, statusUnverified, causeUnavailable, verdictUnverified},
		{"tasks create not granted", "tasks", errProbePermission,
			checkSummaryQueue, statusFailed, causePermissionDenied, verdictFail},
		{"queue migration drift", "queue", fmt.Errorf("%w: 0009 not applied", queue.ErrSchema),
			checkQueueSchema, statusFailed, causeSchema, verdictFail},
		{"queue bad password", "queue", &pgconn.PgError{Code: "28P01"},
			checkQueueSchema, statusFailed, causeMissingCredentials, verdictFail},
		{"session schema drift", "session", errors.Join(errProbeSchema, errors.New("checksum")),
			checkSessionSchema, statusFailed, causeSchema, verdictFail},
		{"bad intake key pair", "tls:/tls/intake.crt", errProbeInvalid,
			checkIntakeTLS, statusFailed, causeInvalid, verdictFail},
		{"expired erase cert", "tls:/tls/erase.crt", errProbeExpired,
			checkEraseTLS, statusFailed, causeExpired, verdictFail},
		{"unclassified error", "staging", errors.New("surprise"),
			checkSessionStaging, statusFailed, causeUnknown, verdictFail},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			fake := &fakeProbes{errs: map[string]error{tc.probe: tc.err}}
			report, _, err := runFakePreflight(t, preflightFullEnv(), fake)
			got := checkOf(t, report, tc.check)
			if got.Status != tc.status || got.Cause != tc.cause {
				t.Fatalf("%s = %s/%s, want %s/%s", tc.check, got.Status, got.Cause, tc.status, tc.cause)
			}
			if report.Verdict != tc.verdict || err == nil {
				t.Fatalf("verdict %s, err %v; want %s and a nonzero exit", report.Verdict, err, tc.verdict)
			}
		})
	}
}

func TestPreflightFailsMissingVendorKeyWithoutReadingIt(t *testing.T) {
	t.Parallel()
	env := preflightFullEnv()
	delete(env, "SONIOX_API_KEY")
	report, out, err := runFakePreflight(t, env, &fakeProbes{})
	if got := checkOf(t, report, checkSonioxKey); got.Status != statusFailed || got.Cause != causeMissing || err == nil {
		t.Fatalf("soniox = %+v, err %v", got, err)
	}
	if got := checkOf(t, report, checkModulateKey); got.Status != statusOK {
		t.Fatalf("modulate = %+v", got)
	}
	if strings.Contains(out, preflightModulate) || strings.Contains(out, fmt.Sprint(len(preflightModulate))) {
		t.Fatal("report reveals the vendor key or its length")
	}
}

func TestPreflightRejectsMalformedSessionWiringWithoutCalls(t *testing.T) {
	t.Parallel()
	env := preflightFullEnv()
	env["GO_BATCH_SESSION_NAMESPACE"] = "wrong/namespace"
	env["GO_BATCH_SESSION_SUMMARY_QUEUE"] = "session-summary"
	fake := &fakeProbes{}
	report, _, err := runFakePreflight(t, env, fake)
	for _, name := range []checkName{checkSessionStaging, checkSummaryQueue} {
		if got := checkOf(t, report, name); got.Status != statusFailed || got.Cause != causeInvalid {
			t.Fatalf("%s = %+v", name, got)
		}
	}
	if err == nil || len(fake.called("staging"))+len(fake.called("tasks")) != 0 {
		t.Fatal("malformed wiring reached a remote probe or exited zero")
	}
}

func TestPreflightAppliesTheSessionRuntimePredicate(t *testing.T) {
	t.Parallel()
	sessionChecks := []checkName{checkSessionSchema, checkSessionMarker, checkSessionStaging, checkSummaryQueue}
	for _, tc := range []struct{ name, key, value string }{
		{"short edge key", "GO_BATCH_SESSION_EDGE_KEY", strings.Repeat("k", 31)},
		{"no compute audience", "GO_BATCH_COMPUTE_AUDIENCE", ""},
		{"no compute subject", "GO_BATCH_COMPUTE_SUBJECT", ""},
		{"bucket not opaque", "GO_BATCH_SESSION_BUCKET", "staging/bucket"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			env := preflightFullEnv()
			// Without the intake listener, readConfig leaves the edge key to the session
			// runtime (outside prod), so only the runtime's own predicate can refuse it.
			for _, key := range []string{"INTAKE_PORT", "INTAKE_TLS_CERT", "INTAKE_TLS_KEY"} {
				delete(env, key)
			}
			env[tc.key] = tc.value
			if sessionWiringValid(env["GO_BATCH_SESSION_EDGE_KEY"], env["GO_BATCH_SESSION_BUCKET"],
				env["GO_BATCH_SESSION_NAMESPACE"], env["GO_BATCH_COMPUTE_AUDIENCE"], env["GO_BATCH_COMPUTE_SUBJECT"]) {
				t.Fatal("fixture does not break the session runtime predicate")
			}
			fake := &fakeProbes{}
			report, _, err := runFakePreflight(t, env, fake)
			for _, name := range sessionChecks {
				if got := checkOf(t, report, name); got.Status != statusFailed || got.Cause != causeInvalid {
					t.Fatalf("%s = %+v", name, got)
				}
			}
			for _, probe := range []string{"session", "marker:demo-workerd", "staging", "tasks"} {
				if calls := fake.called(probe); len(calls) != 0 {
					t.Fatalf("invalid session wiring reached %s: %+v", probe, calls)
				}
			}
			if report.Verdict != verdictFail || err == nil {
				t.Fatalf("verdict %s, err %v", report.Verdict, err)
			}
		})
	}
}

func TestPreflightBoundsEachProbe(t *testing.T) {
	t.Parallel()
	fake := &fakeProbes{blocks: map[string]bool{"session": true}}
	probes := fake.probes()
	// A client that ignores its context must still be cut off at the probe deadline.
	probes.credentials = func(context.Context) error {
		time.Sleep(5 * time.Second)
		return nil
	}
	var out bytes.Buffer
	start := time.Now()
	err := runPreflight(t.Context(), envLookup(preflightFullEnv()), &out, probes)
	if elapsed := time.Since(start); elapsed > 2*time.Second {
		t.Fatalf("preflight took %s past its probe deadline", elapsed)
	}
	var report preflightReport
	if decodeErr := json.Unmarshal(out.Bytes(), &report); decodeErr != nil {
		t.Fatal(decodeErr)
	}
	for _, name := range []checkName{checkSessionSchema, checkGCPCredentials} {
		if got := checkOf(t, report, name); got.Status != statusUnverified || got.Cause != causeTimeout {
			t.Fatalf("%s = %+v", name, got)
		}
	}
	if report.Verdict != verdictUnverified || err == nil {
		t.Fatalf("verdict %s, err %v", report.Verdict, err)
	}
}

func TestPreflightInvalidConfigurationReportsOnlyAClosedCause(t *testing.T) {
	t.Parallel()
	env := fixtureEnv()
	env["DATABASE_URL"] = "postgres://workerd:hunter2-SECRET@db.example.test/queue?sslmode=disable"
	fake := &fakeProbes{}
	report, out, err := runFakePreflight(t, env, fake)
	want := []checkResult{{checkConfig, statusFailed, causeInvalid}}
	if err == nil || report.Verdict != verdictFail || !slices.Equal(report.Checks, want) || len(fake.calls) != 0 {
		t.Fatalf("report %+v, err %v", report, err)
	}
	if strings.Contains(out, "SECRET") || strings.Contains(err.Error(), "SECRET") {
		t.Fatal("invalid configuration echoed the database URL")
	}
}

func TestPreflightOutputLeaksNoSecretsOrRemoteText(t *testing.T) {
	t.Parallel()
	env := preflightFullEnv()
	env["DATABASE_URL"] = "postgres://workerd:pg-SECRET@localhost/queue?sslmode=disable"
	remote := "remote-text-SECRET uid-SECRET ya29.token-SECRET"
	fake := &fakeProbes{errs: map[string]error{
		"queue":                   fmt.Errorf("%s: %w", remote, &pgconn.PgError{Code: "42501", Message: remote}),
		"session":                 errors.New(remote),
		"credentials":             errors.Join(errProbeCredentials, errors.New(remote)),
		"marker:demo-marker-data": fmt.Errorf("%s: %w", remote, &docstore.CallError{Kind: docstore.KindRejected, Code: "PermissionDenied"}),
		"marker:demo-workerd":     errors.New(remote),
		"staging":                 &googleapi.Error{Code: http.StatusForbidden, Message: remote, Body: remote},
		"tasks":                   &googleapi.Error{Code: http.StatusUnauthorized, Message: remote},
		"tls:/tls/erase.crt":      &os.PathError{Op: "open", Path: "/secret-SECRET", Err: os.ErrNotExist},
	}}
	report, out, err := runFakePreflight(t, env, fake)
	for _, secret := range []string{"SECRET", "ya29", "pg-", preflightEdgeKey, "synthetic-staging", "session-staging",
		env["ENCRYPTION_SECRET"], "hunter", "/tls/"} {
		if strings.Contains(out, secret) || strings.Contains(err.Error(), secret) {
			t.Fatalf("output reveals %q: %s", secret, out)
		}
	}
	statuses := []checkStatus{statusOK, statusFailed, statusUnverified, statusSkipped}
	causes := []checkCause{causeNone, causeDisabled, causeMissing, causeInvalid, causeExpired, causeSchema, causeConnect,
		causePermissionDenied, causeNoGrant, causeMissingCredentials, causeNotFound, causeTimeout, causeUnavailable, causeRejected, causeUnknown}
	for _, check := range report.Checks {
		if !slices.Contains(statuses, check.Status) || !slices.Contains(causes, check.Cause) {
			t.Fatalf("check %+v is outside the closed vocabulary", check)
		}
	}
	if got := checkOf(t, report, checkSummaryQueue); got.Cause != causeMissingCredentials {
		t.Fatalf("tasks 401 = %+v", got)
	}
	if got := checkOf(t, report, checkEraseTLS); got.Cause != causeMissing {
		t.Fatalf("erase TLS missing file = %+v", got)
	}
}
