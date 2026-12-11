package main

import (
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/reviewstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func mountReview(b *builder) (apix.Unit, error) {
	mode, _ := b.Env("REVIEW_SURFACE_MODE")
	loops, _ := b.Env("OPEN_LOOPS_ENABLED")
	modeEnabled := oneOf(mode, "on")
	loopsEnabled := !oneOf(loops, "0", "false", "off", "no")
	secret, _ := b.Env("ENCRYPTION_SECRET")
	if b.Docs != nil && modeEnabled && loopsEnabled {
		if err := crypt.Check(secret); err != nil {
			return apix.Unit{}, err
		}
	}
	recap, _ := b.Env("CALLS_RECAP_MODE")
	percent, _ := b.Env("CALLS_RECAP_MODE_SERVE_PERCENT")
	digests, _ := b.Env("CALLS_RECAP_MODE_SERVE_UID_SHA256S")
	store := reviewstore.New(b.Docs, b.Clock, secret, reviewRecapCohort(recap, percent, digests))
	return review.Unit(store, modeEnabled, loopsEnabled), nil
}

// Match the producer's cohort (backend/config/refactor_modes.py:232-265).
func reviewRecapCohort(mode, percent, digests string) func(string) bool {
	cohort := make(map[string]bool)
	for entry := range strings.SplitSeq(digests, ",") {
		cohort[strings.ToLower(strings.TrimSpace(entry))] = true
	}
	percentage, err := strconv.ParseFloat(strings.TrimSpace(percent), 64)
	if err != nil {
		percentage = 0
	}
	return func(uid string) bool {
		switch strings.ToLower(strings.TrimSpace(mode)) {
		case "off":
			return false
		case "serve":
			return true
		}
		digest := sha256.Sum256([]byte(uid))
		if uid != "" && cohort[hex.EncodeToString(digest[:])] {
			return true
		}
		salted := sha256.Sum256([]byte("capture-speaker-notes:wave2:" + uid))
		return uid != "" && percentage > 0 && percentage <= 100 &&
			float64(binary.BigEndian.Uint32(salted[:4]))/float64(1<<32)*100 < percentage
	}
}
