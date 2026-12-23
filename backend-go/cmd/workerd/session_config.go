package main

import (
	"errors"
	"regexp"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchfollow"
)

var summaryQueuePath = regexp.MustCompile(`^projects/([a-zA-Z0-9-]+)/locations/([a-zA-Z0-9-]+)/queues/([a-zA-Z0-9_-]+)$`)

type sessionConfig struct {
	receipts                          receiptConfig
	edgeKey, bucket, namespace        string
	audience, subject, privacySubject string
	modulateKey, sonioxKey            string
	byok, nativeRecord                bool
	disableAmbientIdleOnly            bool
	routeMetrics                      bool
	secondTranscriber                 bool
	chunkRecovery, vendorPause        bool
	vendorConcurrency                 int
	failoverUSD                       float64
	summary                           batchfollow.Dispatch
	// The deployment has no native batch profile binding yet.
	profile batchProfile
	// Separate from worker registration so zero drains existing reservations.
	// Release must bind a funded profile and explicitly select the canary.
	summaryBasisPoints int
}

func (s *sessionConfig) read(lookup lookupEnv) error {
	var err error
	s.nativeRecord, err = parseNativeRecord(lookup(nativeRecordEnv))
	if err != nil {
		return err
	}
	idleOnly, _ := lookup("BATCH_PIPELINE_AMBIENT_IDLE_ONLY_ENABLED")
	s.disableAmbientIdleOnly = strings.EqualFold(strings.TrimSpace(idleOnly), "false")
	metrics, _ := lookup("GO_BATCH_ROUTE_METRICS_ENABLED")
	s.routeMetrics = metrics == "true"
	s.edgeKey, _ = lookup("GO_BATCH_SESSION_EDGE_KEY")
	if s.edgeKey == "" {
		return nil
	}
	// Calibrated to backend/config/batch_pipeline_vendor_health.py DEFAULT_MAX_IN_FLIGHT['soniox'] = 6:
	// prod runs 2 replicas with maxSurge=1 (at most 3 pods during roll), so 3 x 2 = 6 fleet-wide.
	s.vendorConcurrency = 2
	if raw, ok := lookup("GO_BATCH_VENDOR_CONCURRENCY"); ok {
		s.vendorConcurrency, err = strconv.Atoi(raw)
		if err != nil || s.vendorConcurrency < 1 || s.vendorConcurrency > 32 {
			return errors.New("GO_BATCH_VENDOR_CONCURRENCY must be an integer between 1 and 32")
		}
	}
	s.failoverUSD = 20
	if raw, _ := lookup("GO_BATCH_FAILOVER_DAILY_USD"); raw != "" {
		s.failoverUSD, err = strconv.ParseFloat(raw, 64)
		if err != nil || !(s.failoverUSD >= 0 && s.failoverUSD <= 1000) {
			return errors.New("GO_BATCH_FAILOVER_DAILY_USD must be a number between 0 and 1000")
		}
	}
	if err = s.receipts.read(lookup); err != nil {
		return err
	}
	s.bucket, _ = lookup("GO_BATCH_SESSION_BUCKET")
	s.namespace, _ = lookup("GO_BATCH_SESSION_NAMESPACE")
	s.audience, _ = lookup("GO_BATCH_COMPUTE_AUDIENCE")
	s.subject, _ = lookup("GO_BATCH_COMPUTE_SUBJECT")
	s.privacySubject, _ = lookup("GO_BATCH_PRIVACY_SUBJECT")
	if len(s.edgeKey) < 32 || !batchOpaqueID(s.bucket, 223) || !batchOpaqueID(s.namespace, 64) || !strings.HasPrefix(s.namespace, "batch_pipeline_") || s.audience == "" || s.subject == "" {
		return errors.New("invalid session log edge, staging or compute configuration")
	}
	s.byok, err = sessionBYOK(lookup)
	if err != nil {
		return err
	}
	s.secondTranscriber, err = sessionSwitch(lookup, "GO_BATCH_GPU_SECOND_TRANSCRIBER")
	if err != nil {
		return err
	}
	s.vendorPause, err = sessionSwitch(lookup, "GO_BATCH_VENDOR_PAUSE")
	if err != nil {
		return err
	}
	// Off until workerd keeps the audio of chunks it completes: a recovered chunk
	// would otherwise get its words and lose its audio.
	recovery, _ := lookup("GO_BATCH_CHUNK_RECOVERY")
	if recovery != "" && recovery != "off" && recovery != "on" {
		return errors.New("invalid GO_BATCH_CHUNK_RECOVERY; want on or off")
	}
	s.chunkRecovery = recovery == "on"
	s.modulateKey, _ = lookup("MODULATE_API_KEY")
	s.sonioxKey, _ = lookup("SONIOX_API_KEY")
	if strings.TrimSpace(s.modulateKey) == "" || strings.TrimSpace(s.sonioxKey) == "" {
		return errors.New("session requires MODULATE_API_KEY and SONIOX_API_KEY")
	}
	d := &s.summary
	d.Queue, _ = lookup("GO_BATCH_SESSION_SUMMARY_QUEUE")
	d.Handler, _ = lookup("GO_BATCH_SESSION_SUMMARY_HANDLER")
	d.Audience = d.Handler
	d.InvokerSA, _ = lookup("GO_BATCH_SESSION_SUMMARY_INVOKER")
	if *d != (batchfollow.Dispatch{}) && (!summaryQueuePath.MatchString(d.Queue) || !strings.HasPrefix(d.Handler, "https://") || d.InvokerSA == "") {
		return errors.New("invalid session summary dispatch configuration")
	}
	return nil
}

// sessionBYOK reads the BYOK admission kill switch. Unset means on: Python
// decides which owners are BYOK and signs that decision into the owner proof.
func sessionBYOK(lookup lookupEnv) (bool, error) {
	return sessionSwitch(lookup, "GO_BATCH_SESSION_BYOK")
}

// sessionSwitch reads a kill switch that is on unless set to off.
func sessionSwitch(lookup lookupEnv, name string) (bool, error) {
	switch value, _ := lookup(name); value {
	case "", "on":
		return true, nil
	case "off":
		return false, nil
	default:
		return false, errors.New("invalid " + name + "; want on or off")
	}
}
