package main

import (
	"crypto/sha256"
	"encoding/binary"
	"errors"
	"strings"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/captureconfig"
)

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

// checkCustodyGates rejects unsupported custody settings.
func (a *adapterConfig) checkCustodyGates(lookup lookupEnv) error {
	if seal, _ := lookup("GO_RECORD_SEAL"); isTrue(seal) {
		if shadow, _ := lookup("GO_RECORDING_SHADOW"); !isTrue(shadow) {
			return errors.New("GO_RECORD_SEAL requires recording shadow")
		}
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
