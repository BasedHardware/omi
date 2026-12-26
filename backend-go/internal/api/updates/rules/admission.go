package rules

import (
	"math"
	"time"
)

// CandidateTag is stricter than retained reservations, which can omit patch.
func CandidateTag(tag string) bool {
	_, _, ok := macTag(tag, true)
	return ok
}

func validateControl(row map[string]any) *RefusalError {
	invalid := refuse(RefusalParameter, "control_schema")
	if len(row) != 7 || (row["schema_version"] != int64(1) && row["schema_version"] != float64(1)) {
		return invalid
	}
	if _, ok := row["promotion_enabled"].(bool); !ok {
		return invalid
	}
	if g, ok := row["control_generation"].(int64); !ok || g < 0 {
		return invalid
	}
	for _, key := range []string{"latest_reserved_tag", "latest_reserved_at", "latest_reserved_build_number", "admission_updated_at"} {
		if _, ok := row[key]; !ok {
			return invalid
		}
	}
	if row["latest_reserved_tag"] == nil {
		if row["latest_reserved_at"] != nil || row["latest_reserved_build_number"] != nil {
			return invalid
		}
	} else {
		_, build, ok := macTag(textOf(row["latest_reserved_tag"]), false)
		n, valid := Generation(build)
		if !ok || !valid || row["latest_reserved_build_number"] != n {
			return invalid
		}
		if _, ok := row["latest_reserved_at"].(time.Time); !ok {
			return refuse(RefusalState, "reserved_timestamp")
		}
	}
	if _, ok := row["admission_updated_at"].(time.Time); !ok {
		return refuse(RefusalState, "admission_timestamp")
	}
	return nil
}

// ChangeControl mutates a transaction-local document. An exact retry keeps both timestamps.
func ChangeControl(row map[string]any, exists bool, tag string, enable *bool, now time.Time) (bool, *RefusalError) {
	var generation int64
	if exists {
		if err := validateControl(row); err != nil {
			return false, err
		}
		generation, _ = Generation(row["control_generation"])
		if (enable != nil && row["promotion_enabled"] == *enable) || (enable == nil && row["latest_reserved_tag"] == tag) {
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
	if enable != nil && *enable && row["latest_reserved_tag"] == nil {
		return false, refuse(RefusalState, "no_reservation")
	}
	if enable == nil {
		n, refused := nextBuild(row, tag)
		if refused != nil {
			return false, refused
		}
		row["latest_reserved_tag"] = tag
		row["latest_reserved_build_number"] = n
		row["latest_reserved_at"] = now
	} else {
		row["promotion_enabled"] = *enable
	}
	row["control_generation"] = generation + 1
	row["admission_updated_at"] = now
	return true, nil
}

func nextBuild(row map[string]any, tag string) (int64, *RefusalError) {
	version, build, ok := macTag(tag, true)
	n, valid := Generation(build)
	if !ok || !valid {
		return 0, refuse(RefusalParameter, "candidate_tag")
	}
	if current, ok := row["latest_reserved_tag"].(string); ok {
		prev, _, _ := macTag(current, false)
		a, _ := ParseFirmwareVersion(version)
		b, _ := ParseFirmwareVersion(prev)
		previous, _ := Generation(row["latest_reserved_build_number"])
		if n <= previous || a.Compare(b) < 0 {
			return 0, refuse(RefusalState, "roll_forward")
		}
	}
	return n, nil
}

// CaptureAdmission checks the reservation both before evidence reads and at commit.
func CaptureAdmission(row map[string]any, tag string) (int64, *RefusalError) {
	if refused := validateControl(row); refused != nil {
		return 0, refused
	}
	if row["promotion_enabled"] != true || row["latest_reserved_tag"] != tag {
		return 0, refuse(RefusalState, "beta_reservation")
	}
	generation, _ := Generation(row["control_generation"])
	return generation, nil
}
