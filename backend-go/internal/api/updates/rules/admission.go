package rules

import (
	"math"
	"time"
)

// SetAdmission toggles promotion without changing the existing reservation.
func SetAdmission(row map[string]any, exists bool, enabled bool, now time.Time) (bool, *RefusalError) {
	var generation int64
	if exists {
		if err := validateControl(row); err != nil {
			return false, err
		}
		generation, _ = Generation(row["control_generation"])
		if row["promotion_enabled"] == enabled {
			return false, nil
		}
	}
	if !exists {
		row["schema_version"] = int64(1)
		row["promotion_enabled"] = false
		row["latest_reserved_tag"] = nil
		row["latest_reserved_at"] = nil
		row["latest_reserved_build_number"] = nil
	}
	if generation == math.MaxInt64 {
		return false, refuse(RefusalState, "generation_overflow")
	}
	if enabled && row["latest_reserved_tag"] == nil {
		return false, refuse(RefusalState, "no_reservation")
	}
	row["promotion_enabled"] = enabled
	row["control_generation"] = generation + 1
	row["admission_updated_at"] = now
	return true, nil
}
