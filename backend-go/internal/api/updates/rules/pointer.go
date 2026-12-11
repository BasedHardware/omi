package rules

import (
	"math"
	"strconv"
	"time"
)

// Transition is the kind of channel pointer move. The set is closed; what each one checks
// is data in policyOf, and BuildPointer is the only place a pointer is constructed.
type Transition uint8

// The transitions.
const (
	// Promote moves a channel forward to a higher build with normal-path evidence.
	Promote Transition = iota + 1
	// Repoint is an explicit compare-and-swap to any manifest with normal-path evidence.
	Repoint
	// Breakglass is the incident-only move of the macOS beta pointer; any evidence class.
	Breakglass
)

// Transitions lists every Transition value.
func Transitions() []Transition { return []Transition{Promote, Repoint, Breakglass} }

type transitionPolicy struct {
	forwardOnly          bool
	normalEvidenceOnly   bool
	requireCurrentTarget bool
}

func policyOf(t Transition) transitionPolicy {
	switch t {
	case Promote:
		return transitionPolicy{forwardOnly: true, normalEvidenceOnly: true}
	case Repoint:
		return transitionPolicy{normalEvidenceOnly: true, requireCurrentTarget: true}
	case Breakglass:
		return transitionPolicy{requireCurrentTarget: true}
	}
	return transitionPolicy{forwardOnly: true, normalEvidenceOnly: true, requireCurrentTarget: true}
}

// Pointer is a channel pointer: which immutable manifest a platform's channel serves.
type Pointer struct {
	Platform    Platform
	Channel     Channel
	ReleaseID   string
	Version     string
	BuildNumber int64
	Generation  int64
	UpdatedAt   time.Time
	// Serving is the provenance of the backends that were serving when the pointer moved.
	Serving *ServingBackends
}

// StoredPointer is the pointer document as read, before it is trusted. Each field keeps
// whatever the document held; Exists is false when there is no document.
type StoredPointer struct {
	Exists      bool
	ReleaseID   any
	Generation  any
	BuildNumber any
}

// Generation reads a stored generation or build: a non-negative integer, or its decimal
// text. A missing generation is 0.
func Generation(value any) (int64, bool) {
	if value == nil {
		return 0, true
	}
	if n, ok := asInt(value); ok {
		return n, n >= 0
	}
	text, ok := value.(string)
	if !ok || text == "" || asciiDigits(text) != len(text) {
		return 0, false
	}
	n, err := strconv.ParseInt(text, 10, 64)
	return n, err == nil
}

// Move is a requested pointer transition.
type Move struct {
	Transition Transition
	Platform   Platform
	Channel    Channel
	ReleaseID  string
	// ExpectedGeneration and ExpectedCurrent are the caller's compare-and-swap inputs; a nil
	// pointer means the caller did not send one.
	ExpectedGeneration *int64
	ExpectedCurrent    *string
	Serving            *ServingBackends
}

// BuildPointer decides a pointer transition against the manifest it targets. changed is
// false when the pointer already names the release: an acknowledged target is a safe exact
// retry and needs no generation from the caller.
func BuildPointer(current StoredPointer, manifest Manifest, move Move, now time.Time) (pointer Pointer, changed bool, err *RefusalError) {
	policy := policyOf(move.Transition)
	if manifest.Platform() != move.Platform {
		return Pointer{}, false, refuse(RefusalState, "manifest_platform")
	}
	if policy.normalEvidenceOnly && manifest.Tier() == tierEmergency {
		return Pointer{}, false, refuse(RefusalPrecondition, "evidence_not_normal_path")
	}
	if current.Exists && textOf(current.ReleaseID) == move.ReleaseID {
		return Pointer{}, false, nil
	}
	if (policy.requireCurrentTarget || move.ExpectedCurrent != nil) && !sameTarget(current, move.ExpectedCurrent) {
		return Pointer{}, false, refuse(RefusalRelease, "current_release_mismatch")
	}
	generation, ok := Generation(current.Generation)
	if !ok {
		return Pointer{}, false, refuse(RefusalParameter, "generation_form")
	}
	if move.ExpectedGeneration != nil && *move.ExpectedGeneration != generation {
		return Pointer{}, false, refuse(RefusalGeneration, "generation_mismatch")
	}
	if policy.forwardOnly && current.BuildNumber != nil {
		build, valid := Generation(current.BuildNumber)
		if !valid {
			return Pointer{}, false, refuse(RefusalParameter, "build_form")
		}
		if manifest.BuildNumber() <= build {
			return Pointer{}, false, refuse(RefusalState, "roll_forward_only")
		}
	}
	if generation == math.MaxInt64 {
		return Pointer{}, false, refuse(RefusalGeneration, "generation_exhausted")
	}
	if !validServingText(move.Serving) {
		return Pointer{}, false, refuse(RefusalParameter, "serving_backend_text")
	}
	return Pointer{
		Platform: move.Platform, Channel: move.Channel, ReleaseID: move.ReleaseID, Version: manifest.Version(),
		BuildNumber: manifest.BuildNumber(), Generation: generation + 1, UpdatedAt: now, Serving: move.Serving,
	}, true, nil
}

// sameTarget reports whether the stored pointer names exactly the release the caller expects;
// expecting nothing matches only a pointer that names nothing.
func sameTarget(current StoredPointer, expected *string) bool {
	if current.ReleaseID == nil {
		return expected == nil
	}
	currentID, ok := current.ReleaseID.(string)
	return ok && expected != nil && currentID == *expected
}

// CheckStablePromotion validates the generic promotion request before any read: it reaches
// only the macOS stable pointer, and a repoint must bring both compare-and-swap inputs.
func CheckStablePromotion(move Move) *RefusalError {
	switch {
	case move.Platform != MacOS:
		return refuse(RefusalTarget, "platform_not_macos")
	case move.Channel != Stable:
		return refuse(RefusalState, "stable_only")
	case trimPy(move.ReleaseID) == "":
		return refuse(RefusalParameter, "release_id_required")
	case move.Transition != Promote && move.Transition != Repoint:
		return refuse(RefusalState, "operation")
	case move.Transition == Repoint && (move.ExpectedCurrent == nil || move.ExpectedGeneration == nil):
		return refuse(RefusalState, "repoint_needs_expectations")
	}
	return nil
}

// BackendServing is the identity of one backend observed when a pointer moved.
type BackendServing struct {
	ReleaseSHA          Text
	ReleaseChannel      Text
	ChatContractVersion Text
	HealthURL           string
}

// ServingBackends is pointer provenance: what was serving, and when it was read.
type ServingBackends struct {
	Desktop    BackendServing
	API        BackendServing
	CapturedAt string
}

// PyISOFormat renders an instant as Python's datetime.isoformat() does for a UTC value:
// microseconds, omitted when zero, and "+00:00".
func PyISOFormat(t time.Time) string {
	t = t.UTC()
	layout := "2006-01-02T15:04:05"
	if t.Nanosecond()/1000 != 0 {
		layout += ".000000"
	}
	return t.Format(layout) + "+00:00"
}

// RFC3339Z renders an instant as PyISOFormat with "Z" in place of the offset.
func RFC3339Z(t time.Time) string {
	text := PyISOFormat(t)
	return text[:len(text)-len("+00:00")] + "Z"
}

func validServingText(backends *ServingBackends) bool {
	if backends == nil {
		return true
	}
	desktop := backends.Desktop
	return (!desktop.ReleaseChannel.Set || desktop.ReleaseChannel.Value != "") &&
		(!desktop.ChatContractVersion.Set || desktop.ChatContractVersion.Value != "")
}
