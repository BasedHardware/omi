package rules

import (
	"math"
	"strings"
	"time"
)

// Operation is a break-glass operation on the macOS beta pointer. The set is closed.
type Operation string

// The operations.
const (
	// Rollback returns beta to an earlier manifest that was admitted on normal evidence.
	Rollback Operation = "rollback"
	// Rollout moves beta forward to a higher build on emergency evidence.
	Rollout Operation = "rollout"
)

// Operations lists every Operation value.
func Operations() []Operation { return []Operation{Rollback, Rollout} }

// Incident is the bound evidence and compare-and-swap input of one break-glass request.
type Incident struct {
	Operation             Operation
	CurrentReleaseID      string
	TargetReleaseID       string
	ExpectedGeneration    int64
	Actor                 string
	Reason                string
	IncidentURL           string
	RequestID             string
	NormalPathUnavailable Text
}

// Fields returns the request as it is recorded in the audit document.
func (i Incident) Fields() map[string]any {
	fields := map[string]any{
		"current_release_id": i.CurrentReleaseID, "target_release_id": i.TargetReleaseID,
		"expected_generation": i.ExpectedGeneration, "actor": i.Actor, "reason": i.Reason,
		"incident_url": i.IncidentURL, "request_id": i.RequestID, "normal_path_unavailable": nil,
	}
	if i.NormalPathUnavailable.Set {
		fields["normal_path_unavailable"] = i.NormalPathUnavailable.Value
	}
	return fields
}

func present(value string) bool { return trimPy(value) != "" && value == trimPy(value) }

// numberedPath matches <prefix><n> where n is a positive integer with no leading zero, and
// returns what follows the number.
func numberedPath(s, prefix string) (string, bool) {
	rest, ok := strings.CutPrefix(s, prefix)
	if !ok || rest == "" || rest[0] < '1' || rest[0] > '9' {
		return "", false
	}
	return rest[asciiDigits(rest):], true
}

// incidentURL matches an Omi GitHub issue or discussion, optionally followed by /, ? or #.
func incidentURL(url string) bool {
	const base = "https://github.com/BasedHardware/omi/"
	for _, kind := range []string{"issues/", "discussions/"} {
		if rest, ok := numberedPath(url, base+kind); ok {
			return rest == "" || (strings.ContainsRune("/?#", rune(rest[0])) && !strings.Contains(rest, "\n"))
		}
	}
	return false
}

// requestID matches one attempt of one GitHub Actions run of the Omi repository.
func requestID(id string) bool {
	rest, ok := numberedPath(id, "https://github.com/BasedHardware/omi/actions/runs/")
	if !ok {
		return false
	}
	rest, ok = numberedPath(rest, "/attempts/")
	return ok && rest == ""
}

// CheckIncident validates a break-glass request before anything is read.
func CheckIncident(i Incident) *RefusalError {
	required := [][2]string{
		{"current_release_id", i.CurrentReleaseID}, {"target_release_id", i.TargetReleaseID}, {"actor", i.Actor},
		{"reason", i.Reason}, {"incident_url", i.IncidentURL}, {"request_id", i.RequestID},
	}
	for _, field := range required {
		if !present(field[1]) {
			return refuse(RefusalParameter, field[0]+"_required")
		}
	}
	switch {
	case i.Operation != Rollback && i.Operation != Rollout:
		return refuse(RefusalState, "operation")
	case !incidentURL(i.IncidentURL):
		return refuse(RefusalState, "incident_url_form")
	case !requestID(i.RequestID):
		return refuse(RefusalState, "request_id_form")
	case i.ExpectedGeneration < 0:
		return refuse(RefusalParameter, "expected_generation")
	case i.Operation == Rollout && (!i.NormalPathUnavailable.Set || !present(i.NormalPathUnavailable.Value)):
		return refuse(RefusalParameter, "normal_path_unavailable_required")
	}
	return nil
}

// BreakglassFacts is everything the break-glass transaction read.
type BreakglassFacts struct {
	// AuditExists: this request id was already used.
	AuditExists bool
	// Control is the admission control, nil when there is no document or it is invalid.
	Control *Control
	Pointer StoredPointer
	// Stored is the manifest already retained under the target release id, if any.
	Stored *Manifest
	// Emergency is the manifest built from fresh GitHub evidence, for a rollout.
	Emergency *Manifest
}

// BreakglassResult is what the transaction must write, all or nothing.
type BreakglassResult struct {
	// Pointer is the new pointer; PointerChanged is false when beta already named the target.
	Pointer        Pointer
	PointerChanged bool
	// Generation is the pointer generation after the operation.
	Generation int64
	// Paused is the admission control to store: promotion disabled, generation advanced.
	Paused Control
	// Target is the manifest the pointer names; CreateTarget says it must be created.
	Target       Manifest
	CreateTarget bool
}

// DecideBreakglass decides a rollback or emergency rollout of the macOS beta pointer. Every
// accepted request pauses normal admission in the same transaction and is recorded once: a
// request id can never be used twice.
func DecideBreakglass(i Incident, f BreakglassFacts, now time.Time) (BreakglassResult, *RefusalError) {
	if f.AuditExists {
		return BreakglassResult{}, refuse(RefusalState, "request_already_used")
	}
	if f.Control == nil {
		return BreakglassResult{}, refuse(RefusalParameter, "control_schema")
	}
	generation, validGeneration := Generation(f.Pointer.Generation)
	switch {
	case !sameTarget(f.Pointer, &i.CurrentReleaseID):
		return BreakglassResult{}, refuse(RefusalRelease, "current_release_mismatch")
	case !validGeneration:
		return BreakglassResult{}, refuse(RefusalParameter, "generation_form")
	case generation != i.ExpectedGeneration:
		return BreakglassResult{}, refuse(RefusalState, "breakglass_generation_mismatch")
	}
	target, create, err := breakglassTarget(i, f)
	if err != nil {
		return BreakglassResult{}, err
	}
	move := Move{
		Transition: Breakglass, Platform: MacOS, Channel: Beta, ReleaseID: i.TargetReleaseID,
		ExpectedGeneration: &i.ExpectedGeneration, ExpectedCurrent: &i.CurrentReleaseID,
	}
	pointer, changed, err := BuildPointer(f.Pointer, target, move, now)
	if err != nil {
		return BreakglassResult{}, err
	}
	if f.Control.ControlGeneration == math.MaxInt64 {
		return BreakglassResult{}, refuse(RefusalGeneration, "generation_exhausted")
	}
	paused := *f.Control
	paused.PromotionEnabled = false
	paused.ControlGeneration++
	paused.UpdatedAt = now
	result := BreakglassResult{
		Pointer: pointer, PointerChanged: changed, Generation: generation, Paused: paused, Target: target, CreateTarget: create,
	}
	if changed {
		result.Generation = pointer.Generation
	}
	return result, nil
}

func breakglassTarget(i Incident, f BreakglassFacts) (Manifest, bool, *RefusalError) {
	if i.Operation == Rollback {
		switch {
		case f.Stored == nil:
			return Manifest{}, false, refuse(RefusalPrecondition, "rollback_target_absent")
		case f.Stored.Tier() == tierEmergency:
			return Manifest{}, false, refuse(RefusalState, "rollback_target_emergency")
		}
		return *f.Stored, false, nil
	}
	switch {
	case f.Emergency == nil:
		return Manifest{}, false, refuse(RefusalParameter, "emergency_manifest_required")
	case f.Emergency.ReleaseID() != i.TargetReleaseID:
		return Manifest{}, false, refuse(RefusalState, "emergency_target_identity")
	case f.Stored != nil && !f.Stored.Equal(*f.Emergency):
		return Manifest{}, false, refuse(RefusalState, "emergency_target_collision")
	case f.Emergency.Tier() != tierEmergency || f.Emergency.Passed():
		return Manifest{}, false, refuse(RefusalState, "emergency_truth")
	}
	build, ok := Generation(f.Pointer.BuildNumber)
	switch {
	case !ok || f.Pointer.BuildNumber == nil:
		return Manifest{}, false, refuse(RefusalParameter, "build_form")
	case f.Emergency.BuildNumber() <= build:
		return Manifest{}, false, refuse(RefusalState, "emergency_build_not_higher")
	}
	return *f.Emergency, f.Stored == nil, nil
}
