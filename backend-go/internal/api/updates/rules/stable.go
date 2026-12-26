package rules

import (
	"math"
	"time"
)

// StableChange carries the operator's compare-and-swap conditions.
type StableChange struct {
	ReleaseID string
	Repoint   bool
	Expected  *int64
	Current   *string
	Serving   map[string]any
}

// Next checks qualification even on exact retries. Only an explicit repoint
// with both preconditions can move the stable channel backwards.
func (s StableChange) Next(current map[string]any, m Manifest, now time.Time) (map[string]any, bool, *RefusalError) {
	if m.Tier() != tierT2 && m.Tier() != tierSignedSmoke {
		return nil, false, refuse(RefusalPrecondition, "normal_evidence")
	}
	return s.next(current, m, now, Stable)
}

// AdvanceBeta applies only normal signed-smoke promotion without operator overrides.
func AdvanceBeta(current map[string]any, m Manifest, now time.Time) (map[string]any, bool, *RefusalError) {
	if m.Tier() != tierSignedSmoke {
		return nil, false, refuse(RefusalPrecondition, "beta_evidence")
	}
	return StableChange{ReleaseID: m.ReleaseID()}.next(current, m, now, Beta)
}

func (s StableChange) next(current map[string]any, m Manifest, now time.Time, channel Channel) (map[string]any, bool, *RefusalError) {
	if m.Platform() != MacOS {
		return nil, false, refuse(RefusalState, "platform_mismatch")
	}
	if current["release_id"] == s.ReleaseID {
		return current, false, nil
	}
	if s.Current != nil && current["release_id"] != *s.Current {
		return nil, false, refuse(RefusalRelease, "expected_release")
	}
	raw, present := current["generation"]
	n, ok := Generation(raw)
	if !ok || (present && raw == nil) {
		return nil, false, refuse(RefusalParameter, "pointer_generation")
	}
	if s.Expected != nil && *s.Expected != n {
		return nil, false, refuse(RefusalGeneration, "expected_generation")
	}
	if refused := s.checkBuild(current, m); refused != nil {
		return nil, false, refused
	}
	if n == math.MaxInt64 {
		return nil, false, refuse(RefusalState, "generation_overflow")
	}
	p := map[string]any{"platform": "macos", "channel": string(channel), "release_id": s.ReleaseID, "version": m.Version(), "build_number": m.BuildNumber(), "generation": n + 1, "updated_at": now}
	if s.Serving != nil {
		desktop, valid := s.Serving["desktop_backend"].(map[string]any)
		if !valid || desktop["release_channel"] == "" || desktop["chat_contract_version"] == "" {
			return nil, false, refuse(RefusalParameter, "serving_text")
		}
		p["serving_backends"] = s.Serving
	}
	return p, true, nil
}

func (s StableChange) checkBuild(current map[string]any, m Manifest) *RefusalError {
	if !s.Repoint && current["build_number"] != nil {
		build, valid := Generation(current["build_number"])
		if !valid {
			return refuse(RefusalParameter, "pointer_build")
		}
		if build >= m.BuildNumber() {
			return refuse(RefusalState, "roll_forward")
		}
	}
	return nil
}
