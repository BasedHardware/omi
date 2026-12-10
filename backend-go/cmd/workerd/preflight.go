package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"strings"
	"sync"
	"time"
)

// workerd preflight checks the runtime wiring a deployment configures before it serves.
// Every probe is read-only and time-bounded. The probes never run from /ready: a remote
// dependency blip must not take queue workers out of rotation.

const (
	preflightProbeTimeout   = 15 * time.Second
	preflightOverallTimeout = 45 * time.Second
	// preflightMarkerProbeID names a deletion marker no account has, so the read proves
	// authority over account_deletions without touching any account's document. Firestore
	// rejects IDs of the form __name__, so the ID is plain.
	preflightMarkerProbeID = "workerd-preflight-probe"
	cloudPlatformScope     = "https://www.googleapis.com/auth/cloud-platform"
)

// checkName is the closed set of preflight checks, reported in this order.
type checkName string

const (
	checkConfig         checkName = "config"
	checkQueueSchema    checkName = "postgres_queue_schema"
	checkSessionSchema  checkName = "postgres_session_schema"
	checkGCPCredentials checkName = "gcp_credentials"
	checkEraseMarker    checkName = "firestore_erase_marker"
	checkSessionMarker  checkName = "firestore_session_marker"
	checkSessionStaging checkName = "gcs_session_staging"
	checkSummaryQueue   checkName = "cloud_tasks_summary_queue"
	checkModulateKey    checkName = "vendor_modulate_key"
	checkSonioxKey      checkName = "vendor_soniox_key"
	checkEraseTLS       checkName = "tls_erase_keypair"
	checkIntakeTLS      checkName = "tls_intake_keypair"
)

type checkStatus string

const (
	statusOK         checkStatus = "ok"
	statusFailed     checkStatus = "failed"
	statusUnverified checkStatus = "unverified"
	statusSkipped    checkStatus = "skipped"
)

// checkCause is the closed set of reasons. It never carries remote text.
type checkCause string

const (
	causeNone               checkCause = ""
	causeDisabled           checkCause = "disabled"
	causeMissing            checkCause = "missing"
	causeInvalid            checkCause = "invalid"
	causeExpired            checkCause = "expired"
	causeSchema             checkCause = "schema"
	causeConnect            checkCause = "connect"
	causePermissionDenied   checkCause = "permission_denied"
	causeNoGrant            checkCause = "permission_or_not_found"
	causeMissingCredentials checkCause = "missing_credentials"
	causeNotFound           checkCause = "not_found"
	causeTimeout            checkCause = "timeout"
	causeUnavailable        checkCause = "unavailable"
	causeRejected           checkCause = "rejected"
	causeUnknown            checkCause = "unknown"
)

type preflightVerdict string

const (
	verdictPass       preflightVerdict = "pass"
	verdictFail       preflightVerdict = "fail"
	verdictUnverified preflightVerdict = "unverified"
)

type checkResult struct {
	Check  checkName   `json:"check"`
	Status checkStatus `json:"status"`
	Cause  checkCause  `json:"cause,omitempty"`
}

type preflightReport struct {
	Version int              `json:"version"`
	Verdict preflightVerdict `json:"verdict"`
	Checks  []checkResult    `json:"checks"`
}

// Probe outcomes that carry a closed cause of their own.
var (
	errProbeMissing     = errors.New("preflight: required value is missing")
	errProbeInvalid     = errors.New("preflight: value is invalid")
	errProbeExpired     = errors.New("preflight: certificate is outside its validity window")
	errProbeSchema      = errors.New("preflight: schema does not match this binary")
	errProbePermission  = errors.New("preflight: permission not granted")
	errProbeCredentials = errors.New("preflight: credentials unavailable")
	// errProbeNoGrant is a resource that answered with no permission at all, which is how
	// Cloud Tasks reports both a missing grant and a queue that does not exist.
	errProbeNoGrant = errors.New("preflight: permission not granted or resource not found")
)

var (
	stagingPermissions = []string{
		"storage.objects.create", "storage.objects.delete", "storage.objects.get", "storage.objects.list",
	}
	summaryQueuePermissions = []string{"cloudtasks.tasks.create"}
)

// preflightProbes reach the systems a check verifies. Tests replace them.
type preflightProbes struct {
	queueSchema    func(ctx context.Context, cfg config) error
	sessionSchema  func(ctx context.Context, databaseURL string) error
	credentials    func(ctx context.Context) error
	marker         func(ctx context.Context, project, database string) error
	staging        func(ctx context.Context, bucket, prefix string) error
	summaryQueue   func(ctx context.Context, name string) error
	keyPair        func(cert, key string) error
	probeTimeout   time.Duration
	overallTimeout time.Duration
}

func livePreflightProbes() preflightProbes {
	return preflightProbes{
		queueSchema:   probeQueueSchema,
		sessionSchema: probeSessionSchema,
		credentials:   probeCredentials,
		marker:        probeMarker,
		staging: func(ctx context.Context, bucket, prefix string) error {
			return probeStaging(ctx, bucket, prefix)
		},
		summaryQueue: func(ctx context.Context, name string) error { return probeSummaryQueue(ctx, name) },
		keyPair:      func(cert, key string) error { return probeKeyPair(cert, key, time.Now()) },
		probeTimeout: preflightProbeTimeout, overallTimeout: preflightOverallTimeout,
	}
}

// preflightTarget is what the environment turns on. It holds whether a vendor key is
// present, never the key.
type preflightTarget struct {
	cfg                      config
	session, emulator        bool
	sessionValid             bool
	bucket, namespace        string
	summaryQueue             string
	summarySet, summaryValid bool
	modulate, soniox         bool
}

func readPreflightTarget(lookup lookupEnv, cfg config) preflightTarget {
	edgeKey, _ := lookup("GO_BATCH_SESSION_EDGE_KEY")
	audience, _ := lookup("GO_BATCH_COMPUTE_AUDIENCE")
	subject, _ := lookup("GO_BATCH_COMPUTE_SUBJECT")
	emulator, _ := lookup("FIRESTORE_EMULATOR_HOST")
	bucket, _ := lookup("GO_BATCH_SESSION_BUCKET")
	namespace, _ := lookup("GO_BATCH_SESSION_NAMESPACE")
	summaryQueue, _ := lookup("GO_BATCH_SESSION_SUMMARY_QUEUE")
	handler, _ := lookup("GO_BATCH_SESSION_SUMMARY_HANDLER")
	invoker, _ := lookup("GO_BATCH_SESSION_SUMMARY_INVOKER")
	modulate, _ := lookup("MODULATE_API_KEY")
	soniox, _ := lookup("SONIOX_API_KEY")
	return preflightTarget{
		cfg: cfg, session: edgeKey != "", emulator: emulator != "",
		bucket: bucket, namespace: namespace, summaryQueue: summaryQueue,
		summarySet:   summaryQueue != "" || handler != "" || invoker != "",
		summaryValid: strings.HasPrefix(summaryQueue, "projects/") && strings.HasPrefix(handler, "https://") && invoker != "",
		modulate:     modulate != "", soniox: soniox != "",
		sessionValid: sessionWiringValid(edgeKey, bucket, namespace, audience, subject),
	}
}

type plannedCheck struct {
	name  checkName
	probe func(context.Context) error // nil when the surface is off
}

func (t preflightTarget) plan(p preflightProbes) []plannedCheck {
	erase, intake := t.cfg.erase.port != 0, t.cfg.intake.port != 0
	return []plannedCheck{
		{checkQueueSchema, func(ctx context.Context) error { return p.queueSchema(ctx, t.cfg) }},
		{checkSessionSchema, when(t.session, t.sessionWired(func(ctx context.Context) error { return p.sessionSchema(ctx, t.cfg.databaseURL) }))},
		{checkGCPCredentials, when(erase || t.session || !t.emulator, p.credentials)},
		{checkEraseMarker, when(erase, func(ctx context.Context) error {
			return p.marker(ctx, t.cfg.erase.markerProject, t.cfg.erase.markerDatabase)
		})},
		{checkSessionMarker, when(t.session, t.sessionWired(func(ctx context.Context) error {
			return p.marker(ctx, t.cfg.firestoreProject, t.cfg.firestoreDatabase)
		}))},
		{checkSessionStaging, when(t.session, t.sessionWired(t.stagingProbe(p)))},
		{checkSummaryQueue, when(t.session && t.summarySet, t.sessionWired(t.summaryProbe(p)))},
		{checkModulateKey, when(t.session, present(t.modulate))},
		{checkSonioxKey, when(t.session, present(t.soniox))},
		{checkEraseTLS, when(erase, func(context.Context) error { return p.keyPair(t.cfg.erase.cert, t.cfg.erase.key) })},
		{checkIntakeTLS, when(intake, func(context.Context) error { return p.keyPair(t.cfg.intake.cert, t.cfg.intake.key) })},
	}
}

// sessionWired fails a session check as invalid, before any remote call, when the session
// runtime would refuse its own configuration: workerd would exit at startup whatever the
// remote systems say.
func (t preflightTarget) sessionWired(probe func(context.Context) error) func(context.Context) error {
	return func(ctx context.Context) error {
		if !t.sessionValid {
			return errProbeInvalid
		}
		return probe(ctx)
	}
}

func (t preflightTarget) stagingProbe(p preflightProbes) func(context.Context) error {
	return func(ctx context.Context) error {
		if !batchOpaqueID(t.bucket, 223) || !batchOpaqueID(t.namespace, 64) || !strings.HasPrefix(t.namespace, "batch_pipeline_") {
			return errProbeInvalid
		}
		return p.staging(ctx, t.bucket, "batch-pipeline/"+t.namespace+"/session-staging/owners/")
	}
}

func (t preflightTarget) summaryProbe(p preflightProbes) func(context.Context) error {
	return func(ctx context.Context) error {
		if !t.summaryValid {
			return errProbeInvalid
		}
		return p.summaryQueue(ctx, t.summaryQueue)
	}
}

func when(active bool, probe func(context.Context) error) func(context.Context) error {
	if !active {
		return nil
	}
	return probe
}

func present(set bool) func(context.Context) error {
	return func(context.Context) error {
		if !set {
			return errProbeMissing
		}
		return nil
	}
}

// runPreflight writes one JSON report to out. It returns an error unless every check that
// applies passed, so a deploy step can gate on the exit status.
func runPreflight(ctx context.Context, lookup lookupEnv, out io.Writer, probes preflightProbes) error {
	cfg, err := readConfig(lookup, false)
	if err != nil {
		report := preflightReport{Version: 1, Verdict: verdictFail,
			Checks: []checkResult{{Check: checkConfig, Status: statusFailed, Cause: causeInvalid}}}
		return errors.Join(writePreflightReport(out, report), fmt.Errorf("workerd preflight: %w", err))
	}
	overall, cancel := context.WithTimeout(ctx, probes.overallTimeout)
	defer cancel()
	checks := []checkResult{{Check: checkConfig, Status: statusOK}}
	checks = append(checks, runPreflightChecks(overall, readPreflightTarget(lookup, cfg).plan(probes), probes.probeTimeout)...)
	report := preflightReport{Version: 1, Verdict: preflightVerdictOf(checks), Checks: checks}
	if writeErr := writePreflightReport(out, report); writeErr != nil {
		return writeErr
	}
	switch report.Verdict {
	case verdictPass:
		return nil
	case verdictUnverified:
		return errors.New("workerd preflight: some checks could not be verified")
	case verdictFail:
		return errors.New("workerd preflight: required checks failed")
	}
	return errors.New("workerd preflight: unknown verdict")
}

func writePreflightReport(out io.Writer, report preflightReport) error {
	if err := json.NewEncoder(out).Encode(report); err != nil {
		return errors.New("workerd preflight: could not write report")
	}
	return nil
}

func runPreflightChecks(ctx context.Context, checks []plannedCheck, probeTimeout time.Duration) []checkResult {
	results := make([]checkResult, len(checks))
	var group sync.WaitGroup
	for i, check := range checks {
		if check.probe == nil {
			results[i] = checkResult{Check: check.name, Status: statusSkipped, Cause: causeDisabled}
			continue
		}
		group.Go(func() {
			probeCtx, cancel := context.WithTimeout(ctx, probeTimeout)
			defer cancel()
			status, cause := classifyProbe(boundedProbe(probeCtx, check.probe))
			results[i] = checkResult{Check: check.name, Status: status, Cause: cause}
		})
	}
	group.Wait()
	return results
}

// boundedProbe returns by the context's deadline even when a client call ignores it.
func boundedProbe(ctx context.Context, probe func(context.Context) error) error {
	done := make(chan error, 1)
	go func() { done <- probe(ctx) }()
	select {
	case err := <-done:
		return err
	case <-ctx.Done():
		return ctx.Err()
	}
}

func preflightVerdictOf(checks []checkResult) preflightVerdict {
	verdict := verdictPass
	for _, check := range checks {
		switch check.Status {
		case statusFailed:
			return verdictFail
		case statusUnverified:
			verdict = verdictUnverified
		case statusOK, statusSkipped:
		}
	}
	return verdict
}
