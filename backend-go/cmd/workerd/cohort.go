package main

import (
	"crypto/sha256"
	"encoding/binary"
	"strconv"
	"strings"
)

// The cohort grammar is shared with Python and with internal/api/payments, which an API
// unit may not import from outside apix, clock and crypt.

func cohortDigits(s string) bool {
	return s != "" && strings.IndexFunc(s, func(r rune) bool { return r < '0' || r > '9' }) == -1
}

func cohortUID(uid string) bool {
	return uid != "" && len(uid) <= 256 && strings.TrimSpace(uid) == uid &&
		!strings.Contains(uid, "/") && !strings.HasPrefix(uid, "_ramp")
}

// cohort is config/rollout_cohorts.cohort_admits: uid:<uid> and pct:<0..100> tokens, or
// all. Any malformed token denies everyone. The percent bucket is the free-tier-cohort one.
type cohort struct {
	all   bool
	named map[string]bool
	share int
}

// parseCohort returns an empty cohort, which admits nobody, unless every token is valid.
func parseCohort(raw string) (cohort, bool) {
	if strings.EqualFold(strings.TrimSpace(raw), "all") {
		return cohort{all: true}, true
	}
	parsed, percent := cohort{named: map[string]bool{}}, false
	for token := range strings.SplitSeq(raw, ",") {
		name, value, _ := strings.Cut(token, ":")
		value = strings.TrimSpace(value)
		switch strings.ToLower(strings.TrimSpace(name)) {
		case "uid":
			if !cohortUID(value) {
				return cohort{}, false
			}
			parsed.named[value] = true
		case "pct":
			share, valid := cohortPercent(value)
			if percent || !valid {
				return cohort{}, false
			}
			parsed.share, percent = share, true
		default:
			return cohort{}, false
		}
	}
	return parsed, true
}

func (c cohort) admits(uid string) bool {
	if !cohortUID(uid) {
		return false
	}
	hash := sha256.Sum256([]byte("free-tier-cohort:" + uid))
	return c.all || c.named[uid] || int(binary.BigEndian.Uint32(hash[:4])%100) < c.share
}

func cohortPercent(value string) (int, bool) {
	if !cohortDigits(value) {
		return 0, false
	}
	trimmed := strings.TrimLeft(value, "0")
	if trimmed == "" {
		return 0, true
	}
	n, err := strconv.Atoi(trimmed)
	return n, err == nil && n <= 100
}
