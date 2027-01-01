package main

import (
	"crypto/sha256"
	"encoding/binary"
	"errors"
	"fmt"
	"strings"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/captureconfig"
)

// Startup refusals for PUSHD_CUSTODY=live (custody rev 2-5, SCA-8598; built by SCA-8610).
//
// Producer-proof coverage: record seal repair releases a producer token by pod absence only
// when its proof's single pod LIST covered that engine. Until RECORD_PRODUCER_PROOF_COVERAGE
// names pushd, repair's pusher-only proof cannot see a pushd pod, so a pushd producer token
// would be held forever at best, and on a pre-C0 repair image it would be judged dead under a
// live producer. pushd therefore refuses to mint custody before the key says pushd. The key is
// set only after C0's SERVING receipt, its 24 h readback and the permanent floor.
//
// Python divergence: pushd ports Python's production custody configuration only. Each flag
// below changes what Python's pusher writes or when; a pod configured with one would silently
// diverge from Python on the same rows, so it refuses to start instead.
const producerProofCoverageKey = "RECORD_PRODUCER_PROOF_COVERAGE"

func (a *adapterConfig) framedPack(uid string) bool {
	if uid == "" || a.framedPercent == 0 {
		return false
	}
	hash := sha256.Sum256([]byte("audio-custody:" + uid))
	return float64(binary.BigEndian.Uint64(hash[:8]))/(1<<64)*100 < a.framedPercent
}

func isTrue(v string) bool {
	return strings.EqualFold(strings.TrimSpace(v), "true") || strings.TrimSpace(v) == "1"
}

// checkCustodyGates refuses live custody until repair can prove a pushd producer dead, and
// whenever the environment asks for custody behaviour pushd does not port.
func (a *adapterConfig) checkCustodyGates(lookup lookupEnv) error {
	if seal, _ := lookup("GO_RECORD_SEAL"); isTrue(seal) {
		if shadow, _ := lookup("GO_RECORDING_SHADOW"); !isTrue(shadow) {
			return errors.New("GO_RECORD_SEAL requires recording shadow")
		}
	}
	raw, _ := lookup(producerProofCoverageKey)
	engines := map[string]bool{}
	for part := range strings.SplitSeq(raw, ",") {
		if p := strings.TrimSpace(part); p != "" {
			engines[p] = true
		}
	}
	if len(engines) != 2 || !engines["pusher"] || !engines["pushd"] {
		return fmt.Errorf("PUSHD_CUSTODY=live needs %s=pusher,pushd: record seal repair must list pushd pods "+
			"before a pushd producer token exists (set only after C0 SERVING, its 24 h readback and the floor)",
			producerProofCoverageKey)
	}
	var diverging []string
	a.regionalBucket, a.regionalPercent = "", 0
	const enabledKey = "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED"
	enabled, _ := lookup(enabledKey)
	mode, _ := lookup("PUSHD_REGIONAL_RAW_LIVE")
	if isTrue(enabled) {
		if mode != "on" || !strings.EqualFold(enabled, "true") {
			diverging = append(diverging, enabledKey)
		} else if err := a.readRegionalRoute(lookup); err != nil {
			return err
		}
	}
	a.framedPercent = captureconfig.FramedPercent(lookup)
	if v, _ := lookup("LIVE_PRIVACY_LEASE"); strings.EqualFold(strings.TrimSpace(v), "serve") {
		diverging = append(diverging, "LIVE_PRIVACY_LEASE")
	}
	if len(diverging) > 0 {
		return errors.New("PUSHD_CUSTODY=live ports Python's production custody only; unset or zero: " +
			strings.Join(diverging, ", "))
	}
	return nil
}

// Percent controls only new reservations. A zero or invalid percent must
// still discover earlier routes. Never redirect those to the private bucket.
func (a *adapterConfig) readRegionalRoute(lookup lookupEnv) error {
	bucket, _ := lookup("BUCKET_AUDIO_CANONICAL_REGIONAL")
	derived, _ := lookup("BUCKET_AUDIO_DERIVED")
	bucket = strings.TrimSpace(bucket)
	if bucket == "" || bucket == a.privateBucket || bucket == strings.TrimSpace(derived) {
		return errors.New("PUSHD_REGIONAL_RAW_LIVE=on needs a distinct BUCKET_AUDIO_CANONICAL_REGIONAL")
	}
	a.regionalBucket = bucket
	a.regionalPercent = captureconfig.CustodyPercent(lookup, "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT")
	return nil
}
