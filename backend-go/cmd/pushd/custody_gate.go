package main

import (
	"errors"
	"fmt"
	"strconv"
	"strings"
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

// custodyDivergence is one Python custody flag pushd does not port, and the values that
// would make Python behave differently from pushd.
type custodyDivergence struct {
	key      string
	diverges func(string) bool
}

func positiveNumber(v string) bool {
	n, err := strconv.ParseFloat(strings.TrimSpace(v), 64)
	return err != nil || n > 0
}

func isTrue(v string) bool {
	return strings.EqualFold(strings.TrimSpace(v), "true") || strings.TrimSpace(v) == "1"
}

func custodyDivergences() []custodyDivergence {
	return []custodyDivergence{
		{"AUDIO_CUSTODY_FRAMED_PERCENT", positiveNumber},
		{"LIVE_PRIVACY_LEASE", func(v string) bool { return strings.EqualFold(strings.TrimSpace(v), "serve") }},
		{"PUSHER_STORAGE_PCM_BUDGET_MB", positiveNumber},
		{"PUSHER_RECORD_CLOSE_NOTIFY_ENABLED", isTrue},
	}
}

// checkCustodyGates refuses live custody until repair can prove a pushd producer dead, and
// whenever the environment asks for custody behaviour pushd does not port.
func (a *adapterConfig) checkCustodyGates(lookup lookupEnv) error {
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
	for _, d := range custodyDivergences() {
		if v, ok := lookup(d.key); ok && v != "" && d.diverges(v) {
			diverging = append(diverging, d.key)
		}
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
	raw, _ := lookup("AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT")
	percent, err := strconv.ParseFloat(strings.TrimSpace(raw), 64)
	if err == nil && percent > 0 && percent <= 100 {
		a.regionalPercent = percent
	}
	return nil
}
