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

// cohortAdmits is config/rollout_cohorts.cohort_admits: uid:<uid> and pct:<0..100> tokens, or
// all. Any malformed token denies everyone. The percent bucket is the free-tier-cohort one.
func cohortAdmits(uid, raw string) bool {
	if !cohortUID(uid) {
		return false
	}
	if strings.EqualFold(strings.TrimSpace(raw), "all") {
		return true
	}
	share, named := -1, false
	for token := range strings.SplitSeq(raw, ",") {
		name, value, _ := strings.Cut(token, ":")
		value = strings.TrimSpace(value)
		switch strings.ToLower(strings.TrimSpace(name)) {
		case "uid":
			if !cohortUID(value) {
				return false
			}
			named = named || uid == value
		case "pct":
			parsed, valid := cohortPercent(value)
			if share >= 0 || !valid {
				return false
			}
			share = parsed
		default:
			return false
		}
	}
	hash := sha256.Sum256([]byte("free-tier-cohort:" + uid))
	return named || int(binary.BigEndian.Uint32(hash[:4])%100) < share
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
