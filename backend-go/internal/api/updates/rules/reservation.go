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

// ReserveCandidate permits only a higher build and a non-decreasing version.
// A new admission record starts paused and only the operator may enable it.
func ReserveCandidate(row map[string]any, exists bool, tag string, now time.Time) (int64, bool, *RefusalError) {
	version, build, ok := macTag(tag, true)
	number, valid := Generation(build)
	if !ok || !valid {
		return 0, false, refuse(RefusalParameter, "candidate_tag")
	}
	var generation int64
	if exists {
		if invalid := validateControl(row); invalid != nil {
			return 0, false, invalid
		}
		generation, _ = Generation(row["control_generation"])
		if row["latest_reserved_tag"] == tag {
			return generation, false, nil
		}
		if prior, found := row["latest_reserved_tag"].(string); found {
			v, _, _ := macTag(prior, false)
			before, _ := ParseFirmwareVersion(v)
			after, _ := ParseFirmwareVersion(version)
			previous, _ := Generation(row["latest_reserved_build_number"])
			if number <= previous || after.Compare(before) < 0 {
				return 0, false, refuse(RefusalState, "roll_forward")
			}
		}
	} else {
		row["schema_version"] = int64(1)
		row["promotion_enabled"] = false
	}
	if generation == math.MaxInt64 {
		return 0, false, refuse(RefusalState, "generation_overflow")
	}
	row["control_generation"] = generation + 1
	row["latest_reserved_tag"] = tag
	row["latest_reserved_build_number"] = number
	row["latest_reserved_at"] = now
	row["admission_updated_at"] = now
	return generation + 1, true, nil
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

// AdvanceBeta builds a forward-only macOS pointer from signed candidate evidence.
func AdvanceBeta(current map[string]any, m Manifest, now time.Time) (map[string]any, bool, *RefusalError) {
	if m.Tier() != tierSignedSmoke || m.Platform() != MacOS {
		return nil, false, refuse(RefusalPrecondition, "beta_evidence")
	}
	if current["release_id"] == m.ReleaseID() {
		return current, false, nil
	}
	raw, present := current["generation"]
	generation, ok := Generation(raw)
	if !ok || (present && raw == nil) || generation == math.MaxInt64 {
		return nil, false, refuse(RefusalParameter, "pointer_generation")
	}
	if current["build_number"] != nil {
		build, valid := Generation(current["build_number"])
		if !valid || build >= m.BuildNumber() {
			return nil, false, refuse(RefusalState, "roll_forward")
		}
	}
	return map[string]any{"platform": "macos", "channel": "beta", "release_id": m.ReleaseID(), "version": m.Version(), "build_number": m.BuildNumber(), "generation": generation + 1, "updated_at": now}, true, nil
}
