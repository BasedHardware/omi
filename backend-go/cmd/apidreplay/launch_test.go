package apidreplay

import (
	"crypto/sha256"
	"encoding/binary"
	"strconv"
	"strings"
)

// any_legacy_admission_enabled makes missing or invalid launch configuration
// an error for selected live/sync users. Python keeps the batch lane closed.
func launchRequired(lookup func(string) (string, bool)) func(string) bool {
	enabled, _ := lookup("STT_CAP_DISPATCH_ENFORCEMENT")
	if !strings.EqualFold(enabled, "true") {
		return nil
	}
	lanes, set := lookup("STT_CAP_DISPATCH_LANES")
	if !set || strings.TrimSpace(lanes) == "" {
		lanes = "live"
	}
	selected := false
	for lane := range strings.SplitSeq(lanes, ",") {
		switch strings.ToLower(strings.TrimSpace(lane)) {
		case "live", "sync":
			selected = true
		case "batch":
		default:
			return nil
		}
	}
	if !selected {
		return nil
	}
	raw, _ := lookup("STT_CAP_DISPATCH_COHORT")
	return dispatchCohort(raw)
}

// config.rollout_cohorts.parse_cohort rejects the whole selection on a
// malformed token. The environment is the initial dispatch snapshot.
func dispatchCohort(raw string) func(string) bool {
	valid := func(uid string) bool {
		return uid != "" && len(uid) <= 256 && !strings.HasPrefix(uid, "_ramp") && !strings.Contains(uid, "/") && strings.TrimSpace(uid) == uid
	}
	if strings.EqualFold(strings.TrimSpace(raw), "all") {
		return valid
	}
	named := map[string]bool{}
	percent := -1
	for token := range strings.SplitSeq(raw, ",") {
		key, value, _ := strings.Cut(token, ":")
		value = strings.TrimSpace(value)
		switch strings.ToLower(strings.TrimSpace(key)) {
		case "uid":
			if !valid(value) {
				return nil
			}
			named[value] = true
		case "pct":
			n, err := strconv.ParseUint(value, 10, 8)
			if err != nil || n > 100 || percent >= 0 {
				return nil
			}
			percent = int(n)
		default:
			return nil
		}
	}
	return func(uid string) bool {
		hash := sha256.Sum256([]byte("free-tier-cohort:" + uid))
		return valid(uid) && (named[uid] || int(binary.BigEndian.Uint32(hash[:4])%100) < percent)
	}
}
