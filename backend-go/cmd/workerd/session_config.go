package main

import (
	"context"
	"errors"
	"log/slog"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchfollow"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

// One 30-minute unit holds ~58 MB of PCM plus WAV and upload buffers.
const recordReadSlots = 2

var summaryQueuePath = regexp.MustCompile(`^projects/([a-zA-Z0-9-]+)/locations/([a-zA-Z0-9-]+)/queues/([a-zA-Z0-9_-]+)$`)

type sessionConfig struct {
	chunkRecovery                     chunkRecovery
	chunkRetention                    chunkRetention
	receipts                          receiptConfig
	primary, derived, regional        string
	edgeKey, bucket, namespace        string
	audience, subject, privacySubject string
	modulateKey, sonioxKey            string
	byok, nativeRecord                bool
	disableAmbientIdleOnly            bool
	disableRepeatCheck                bool
	routeMetrics                      bool
	secondTranscriber                 bool
	keepStagedAudio                   bool
	saveAudio, pullAudio              bool
	saverKey                          string
	// vendorConcurrency is every vendor call a pod may hold. sonioxConcurrency of them
	// are Soniox's own and the rest Modulate's; zero lets both routes share them all.
	vendorConcurrency, sonioxConcurrency int
	summary                              batchfollow.Dispatch
	// The deployment has no native batch profile binding yet.
	profile batchProfile
	// Separate from worker registration so zero drains existing reservations.
	// Release must bind a funded profile and explicitly select the canary.
	summaryBasisPoints int
	// parts admits owners to multipart transcript writes.
	parts partsSwitch
}

// partsSwitch is config/conversations_v3.multipart_transcript_write_enabled. Off, or an
// unset, empty or malformed cohort, admits nobody.
type partsSwitch struct {
	on, valid bool
	cohort    cohort
}

func readParts(lookup lookupEnv) partsSwitch {
	raw, _ := lookup("CONVERSATIONS_V3_MULTIPART_WRITES")
	switch strings.ToLower(strings.TrimSpace(raw)) {
	case "1", "true", "on", "yes":
	default:
		return partsSwitch{}
	}
	members, _ := lookup("CONVERSATIONS_V3_MULTIPART_WRITE_COHORT")
	parsed, valid := parseCohort(members)
	return partsSwitch{on: true, valid: valid, cohort: parsed}
}

func (p partsSwitch) admits(uid string) bool { return p.on && p.cohort.admits(uid) }

// log says whom the switch covers. The cohort can hold user IDs, so it gives only their number.
func (p partsSwitch) log(logger *slog.Logger) {
	logger.Info("go_batch_transcript_parts", "on", p.on, "cohort_valid", p.valid,
		"everyone", p.cohort.all, "percent", p.cohort.share, "named_users", len(p.cohort.named))
}

// parseVendorConcurrency reads "N", slots both vendors share, or "M+S", M slots for
// Modulate and S for Soniox. It is one variable because the install preflight admits only
// the env names it lists. The total bounds the Postgres connections a pod pins.
func parseVendorConcurrency(raw string) (total, soniox int, err error) {
	first, second, split := strings.Cut(raw, "+")
	total, err = strconv.Atoi(first)
	valid := err == nil && total >= 1
	if split {
		soniox, err = strconv.Atoi(second)
		valid = valid && err == nil && soniox >= 1
		total += soniox
	}
	if !valid || total > 32 {
		return 0, 0, errors.New("GO_BATCH_VENDOR_CONCURRENCY must be N or MODULATE+SONIOX, positive integers totalling at most 32")
	}
	return total, soniox, nil
}

func (s *sessionConfig) readAll(lookup lookupEnv) error {
	var err error
	if s.chunkRecovery, err = readChunkRecovery(lookup); err != nil {
		return err
	}
	if s.chunkRetention, err = readChunkRetention(lookup); err != nil {
		return err
	}
	return s.read(lookup)
}

func (s *sessionConfig) readSwitches(lookup lookupEnv) error {
	repeatCheck, _ := lookup("GO_BATCH_REPEAT_CHECK_ENABLED")
	if repeatCheck != "" && repeatCheck != "on" && repeatCheck != "off" {
		return errors.New("invalid GO_BATCH_REPEAT_CHECK_ENABLED; want on or off")
	}
	s.disableRepeatCheck = repeatCheck == "off"
	idleOnly, _ := lookup("BATCH_PIPELINE_AMBIENT_IDLE_ONLY_ENABLED")
	s.disableAmbientIdleOnly = strings.EqualFold(strings.TrimSpace(idleOnly), "false")
	metrics, _ := lookup("GO_BATCH_ROUTE_METRICS_ENABLED")
	s.routeMetrics = metrics == "true"
	return nil
}

func (s *sessionConfig) read(lookup lookupEnv) error {
	var err error
	s.nativeRecord, err = parseNativeRecord(lookup(nativeRecordEnv))
	if err != nil {
		return err
	}
	s.parts = readParts(lookup)
	if err = s.readSwitches(lookup); err != nil {
		return err
	}
	s.edgeKey, _ = lookup("GO_BATCH_SESSION_EDGE_KEY")
	if s.edgeKey == "" {
		return nil
	}
	// Calibrated to backend/config/batch_pipeline_vendor_health.py DEFAULT_MAX_IN_FLIGHT['soniox'] = 6:
	// prod runs 2 replicas with maxSurge=1 (at most 3 pods during roll), so 3 x 2 = 6 fleet-wide.
	s.vendorConcurrency = 2
	if raw, ok := lookup("GO_BATCH_VENDOR_CONCURRENCY"); ok {
		s.vendorConcurrency, s.sonioxConcurrency, err = parseVendorConcurrency(raw)
		if err != nil {
			return err
		}
	}
	if err = s.receipts.read(lookup); err != nil {
		return err
	}
	s.readRecordBuckets(lookup)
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
	s.keepStagedAudio, err = sessionSwitch(lookup, "GO_BATCH_KEEP_STAGED_AUDIO")
	if err != nil {
		return err
	}
	if err = s.readAudio(lookup); err != nil {
		return err
	}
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

func (s *sessionConfig) readAudio(lookup lookupEnv) error {
	var err error
	s.saverKey, _ = lookup("GO_BATCH_AUDIO_SAVER_KEY")
	if s.saverKey != "" && (len(s.saverKey) < 32 || s.saverKey == s.edgeKey) {
		return errors.New("invalid GO_BATCH_AUDIO_SAVER_KEY")
	}
	const mode = "GO_BATCH_SAVE_SESSION_AUDIO"
	raw, _ := lookup(mode)
	s.pullAudio = raw == "pull"
	if s.pullAudio {
		if s.saverKey == "" {
			return errors.New("pull requires GO_BATCH_AUDIO_SAVER_KEY")
		}
		s.saveAudio = false
	} else if s.saveAudio, err = sessionSwitch(lookup, mode); err != nil {
		return err
	}
	return nil
}

func (s *sessionConfig) readRecordBuckets(lookup lookupEnv) {
	s.primary, _ = lookup("BUCKET_PRIVATE_CLOUD_SYNC")
	s.regional, _ = lookup("BUCKET_AUDIO_CANONICAL_REGIONAL")
	if skip, _ := lookup("AUDIO_DERIVED_CHUNKS_SKIP_ENABLED"); skip == "false" {
		s.derived, _ = lookup("BUCKET_AUDIO_DERIVED")
	}
}

func (cfg *config) configureSessionStore(store *sessionstore.Store, logger *slog.Logger) {
	store.DisableRepeatCheck = cfg.session.disableRepeatCheck
	store.DisableAmbientIdleOnly = cfg.session.disableAmbientIdleOnly
	store.SecondTranscriber = cfg.session.secondTranscriber
	store.KeepStagedAudio = cfg.session.keepStagedAudio
	cfg.session.parts.log(logger)
	if stall := cfg.postFenceStall; stall > 0 {
		store.AfterFence = func(ctx context.Context, handle string) {
			slog.Warn("go_batch_fault_post_fence_stall", "handle", handle, "stall", stall)
			select {
			case <-time.After(stall):
			case <-ctx.Done():
			}
		}
	}
}
