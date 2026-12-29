package rules

import (
	"maps"
	"math"
	"time"
)

// Incident holds a validated operator request and the four records read in the transaction.
type Incident struct {
	Request, Control, Current, Audit, Stored map[string]any
	Emergency                                Manifest
}

// Resolve checks audit replay before CAS. An exact rollback retry only republishes
// the retained manifest, even if admission has subsequently resumed.
func (i Incident) Resolve() (Manifest, bool, *RefusalError) {
	if refused := validateControl(i.Control); refused != nil {
		return Manifest{}, false, refused
	}
	if i.Audit != nil {
		if !i.replay() {
			return Manifest{}, false, refuse(RefusalState, "used_request")
		}
		target, refused := i.retained()
		return target, true, refused
	}
	if i.Current["release_id"] != i.Request["current_release_id"] {
		return Manifest{}, false, refuse(RefusalRelease, "wrong_current")
	}
	raw, present := i.Current["generation"]
	gen, ok := Generation(raw)
	if !ok || (present && raw == nil) {
		return Manifest{}, false, refuse(RefusalParameter, "invalid_generation")
	}
	if gen != i.Request["expected_generation"] {
		return Manifest{}, false, refuse(RefusalState, "incident_generation")
	}
	if i.Request["operation"] == "rollback" {
		target, refused := i.retained()
		if target.Tier() == tierEmergency {
			return Manifest{}, false, refuse(RefusalState, "rollback_emergency")
		}
		return target, false, refused
	}
	target, refused := i.rollout()
	return target, false, refused
}

func (i Incident) replay() bool {
	if i.Request["operation"] != "rollback" {
		return false
	}
	for key, v := range i.Request {
		if i.Audit[key] != v {
			return false
		}
	}
	gen, ok := asInt(i.Request["expected_generation"])
	return ok && i.Audit["resulting_generation"] == gen+1 && i.Current["generation"] == gen+1 && i.Current["release_id"] == i.Request["target_release_id"]
}

func (i Incident) retained() (Manifest, *RefusalError) {
	if i.Stored == nil {
		return Manifest{}, refuse(RefusalPrecondition, "missing_target")
	}
	return ValidateManifest(i.Stored)
}

func (i Incident) rollout() (Manifest, *RefusalError) {
	target := i.Emergency
	if target.Tier() != tierEmergency || target.ReleaseID() != i.Request["target_release_id"] {
		return Manifest{}, refuse(RefusalState, "invalid_emergency")
	}
	if i.Stored != nil {
		previous, refused := i.retained()
		if refused != nil {
			return Manifest{}, refused
		}
		if !target.Equal(previous) {
			return Manifest{}, refuse(RefusalState, "emergency_collision")
		}
	}
	n, valid := Generation(i.Current["build_number"])
	if !valid || i.Current["build_number"] == nil {
		return Manifest{}, refuse(RefusalParameter, "bad_build")
	}
	if target.BuildNumber() <= n {
		return Manifest{}, refuse(RefusalState, "emergency_build")
	}
	return target, nil
}

// Pause builds the incident records without mutating the operator request.
func (i Incident) Pause(target Manifest, digest string, now time.Time) (map[string]any, *RefusalError) {
	change := StableChange{ReleaseID: textOf(i.Request["target_release_id"]), Repoint: true}
	p, _, refused := change.next(i.Current, target, now, Beta)
	if refused != nil {
		return nil, refused
	}
	generation, ok := asInt(i.Control["control_generation"])
	if !ok || generation == math.MaxInt64 {
		return nil, refuse(RefusalState, "admission_generation")
	}
	i.Control["promotion_enabled"] = false
	i.Control["control_generation"] = generation + 1
	i.Control["admission_updated_at"] = now
	maps.Copy(i.Audit, i.Request)
	i.Audit["schema_version"] = int64(1)
	i.Audit["platform"] = "macos"
	i.Audit["channel"] = "beta"
	i.Audit["target_manifest_sha256"] = digest
	i.Audit["resulting_generation"] = p["generation"]
	i.Audit["created_at"] = RFC3339Z(now)
	return p, nil
}
