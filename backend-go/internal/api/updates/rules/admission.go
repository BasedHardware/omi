package rules

import (
	"math"
	"strconv"
	"strings"
	"time"
)

// Control is the single beta admission document: whether promotion is enabled and which
// candidate is reserved. Promotion of a candidate is fenced by ControlGeneration, which
// every change increments.
type Control struct {
	PromotionEnabled bool
	// ReservedTag is the latest reserved candidate, "" when none was ever reserved.
	ReservedTag       string
	ReservedBuild     int64
	ControlGeneration int64
	ReservedAt        time.Time
	UpdatedAt         time.Time
}

func controlFields() []string {
	return []string{
		"schema_version", "promotion_enabled", "latest_reserved_tag", "latest_reserved_build_number",
		"control_generation", "latest_reserved_at", "admission_updated_at",
	}
}

// betaTag reads a canonical macOS candidate tag: version padded to three parts, and build.
func betaTag(tag string) (version [3]int64, build int64, ok bool) {
	text, buildText, ok := macTag(tag, false)
	if !ok {
		return version, 0, false
	}
	build, valid := Generation(buildText)
	if !valid {
		return version, 0, false
	}
	for i, text := range strings.Split(text, ".") {
		part, err := strconv.ParseInt(text, 10, 64)
		if err != nil {
			return version, 0, false
		}
		version[i] = part
	}
	return version, build, true
}

// CandidateTag reports whether tag is a canonical macOS candidate tag.
func CandidateTag(tag string) bool {
	_, _, ok := betaTag(tag)
	return ok
}

func compareVersions(a, b [3]int64) int {
	for i := range a {
		if a[i] != b[i] {
			if a[i] < b[i] {
				return -1
			}
			return 1
		}
	}
	return 0
}

func utcTime(value any) (time.Time, bool) {
	t, ok := value.(time.Time)
	return t, ok
}

// ReadControl decodes the stored control document exactly; an unknown schema fails closed.
func ReadControl(raw map[string]any) (Control, *RefusalError) {
	invalid := refuse(RefusalParameter, "control_schema")
	if exactFields(raw, controlFields(), nil, "control") != nil || len(raw) != len(controlFields()) {
		return Control{}, invalid
	}
	version, isInt := asInt(raw["schema_version"])
	enabled, isBool := raw["promotion_enabled"].(bool)
	generation, hasGeneration := asInt(raw["control_generation"])
	updated, hasUpdated := utcTime(raw["admission_updated_at"])
	if !isInt || version != 1 || !isBool || !hasGeneration || generation < 0 {
		return Control{}, invalid
	}
	stale := refuse(RefusalState, "control_timestamps")
	control := Control{PromotionEnabled: enabled, ControlGeneration: generation, UpdatedAt: updated}
	if raw["latest_reserved_tag"] == nil {
		if raw["latest_reserved_build_number"] != nil || raw["latest_reserved_at"] != nil {
			return Control{}, invalid
		}
		if !hasUpdated {
			return Control{}, stale
		}
		return control, nil
	}
	tag := textOf(raw["latest_reserved_tag"])
	_, tagBuild, ok := betaTag(tag)
	if !ok {
		return Control{}, refuse(RefusalParameter, "candidate_tag")
	}
	build, isInt := asInt(raw["latest_reserved_build_number"])
	reserved, hasReserved := utcTime(raw["latest_reserved_at"])
	if !isInt || build <= 0 || build != tagBuild {
		return Control{}, invalid
	}
	if !hasReserved || !hasUpdated {
		return Control{}, stale
	}
	control.ReservedTag, control.ReservedBuild, control.ReservedAt = tag, build, reserved
	return control, nil
}

// Reserve fences one candidate before it becomes canonical. The first reservation creates
// the control document with promotion disabled. Reserving the reserved tag again changes
// nothing. A different tag must roll forward: a higher build and a version that is not lower.
func Reserve(current *Control, tag string, now time.Time) (next Control, changed bool, err *RefusalError) {
	version, build, ok := betaTag(tag)
	if !ok {
		return Control{}, false, refuse(RefusalParameter, "candidate_tag")
	}
	if current == nil {
		return Control{ReservedTag: tag, ReservedBuild: build, ControlGeneration: 1, ReservedAt: now, UpdatedAt: now}, true, nil
	}
	if current.ReservedTag == tag {
		return *current, false, nil
	}
	if current.ReservedTag != "" {
		currentVersion, currentBuild, _ := betaTag(current.ReservedTag)
		if build <= currentBuild || compareVersions(version, currentVersion) < 0 {
			return Control{}, false, refuse(RefusalState, "reservation_must_roll_forward")
		}
	}
	if current.ControlGeneration == math.MaxInt64 {
		return Control{}, false, refuse(RefusalGeneration, "generation_exhausted")
	}
	next = *current
	next.ReservedTag, next.ReservedBuild = tag, build
	next.ControlGeneration++
	next.ReservedAt, next.UpdatedAt = now, now
	return next, true, nil
}

// SetAdmission pauses or resumes promotion. Resuming needs a reservation. An initial pause
// before any reservation is itself a recorded state.
func SetAdmission(current *Control, enabled bool, now time.Time) (next Control, changed bool, err *RefusalError) {
	if current == nil {
		if enabled {
			return Control{}, false, refuse(RefusalState, "resume_without_reservation")
		}
		return Control{ControlGeneration: 1, UpdatedAt: now}, true, nil
	}
	if current.PromotionEnabled == enabled {
		return *current, false, nil
	}
	if enabled && current.ReservedTag == "" {
		return Control{}, false, refuse(RefusalState, "resume_without_reservation")
	}
	if current.ControlGeneration == math.MaxInt64 {
		return Control{}, false, refuse(RefusalGeneration, "generation_exhausted")
	}
	next = *current
	next.PromotionEnabled = enabled
	next.ControlGeneration++
	next.UpdatedAt = now
	return next, true, nil
}

// Admission says whether a candidate may be promoted now. The set is closed.
type Admission uint8

// The admission values.
const (
	Admitted Admission = iota + 1
	// AdmissionUnavailable: there is no control document. Absence is not permission.
	AdmissionUnavailable
	AdmissionDisabled
	// AdmissionOtherCandidate: the reservation names a different candidate.
	AdmissionOtherCandidate
	// AdmissionGenerationChanged: the control changed after it was captured.
	AdmissionGenerationChanged
)

// Admissions lists every Admission value.
func Admissions() []Admission {
	return []Admission{Admitted, AdmissionUnavailable, AdmissionDisabled, AdmissionOtherCandidate, AdmissionGenerationChanged}
}

// Admit decides whether tag may be promoted under the control document. captured is the
// generation read before the candidate's evidence was fetched, or nil when capturing: any
// reservation or pause committed in between changes the generation and refuses.
func Admit(control *Control, tag string, captured *int64) Admission {
	_, build, ok := betaTag(tag)
	switch {
	case control == nil:
		return AdmissionUnavailable
	case !control.PromotionEnabled:
		return AdmissionDisabled
	case captured != nil && *captured != control.ControlGeneration:
		return AdmissionGenerationChanged
	case !ok || control.ReservedTag != tag || control.ReservedBuild != build:
		return AdmissionOtherCandidate
	}
	return Admitted
}
