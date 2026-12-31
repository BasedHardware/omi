package edge

import (
	"encoding/json"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
)

// CloudAdmission separates named/full enrollment from the upload-only percentage canary.
func CloudAdmission(s rules.FlagSnapshot, uid string) (enforce, percent bool) {
	if s.RefreshFailed || !s.Loaded || s.Age > 5*time.Minute || uid == "" {
		return false, false
	}
	for _, r := range s.Rules {
		if r.Key != "cloud_admission_gate" || !r.Active || slices.Contains(r.DenyUIDs, uid) {
			continue
		}
		if slices.Contains(r.AllowUIDs, uid) {
			return true, false
		}
		if !rolloutHash.Available() {
			return false, false
		}
		bucket := rolloutBucket(r.Key, uid)
		r.Platforms = nil
		var payload map[string]float64
		if json.Unmarshal([]byte(r.Payload), &payload) == nil && len(payload) == 1 {
			full := r
			full.Rollout = payload["full_rollout_percentage"]
			if full.Rollout > 0 && full.Rollout <= 100 && rules.Evaluate(full, uid, "", bucket).Enabled {
				return true, false
			}
		}
		return false, rules.Evaluate(r, uid, "", bucket).Enabled
	}
	return false, false
}
