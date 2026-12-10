package rules_test

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
)

func manifestFor(t *testing.T, tag, version string, build int64, tier, asset string) rules.Manifest {
	t.Helper()
	base := "https://github.com/BasedHardware/omi/releases/download/" + tag
	doc := map[string]any{
		"schema_version": int64(1), "release_id": tag, "platform": "macos", "version": version, "build_number": build,
		"app_source_sha": "1111111111111111111111111111111111111111", "zip_url": base + "/Omi.zip",
		"zip_sha256": "sha256:" + hex64('a'), "dmg_url": base + "/omi.dmg", "dmg_sha256": "sha256:" + hex64('b'),
		"ed_signature": "sig==", "qualification_evidence_asset": asset, "qualification_evidence_sha256": "sha256:" + hex64('c'),
		"qualification_tier": tier, "qualification_passed": false, "backend_mode": "app_only",
		"compatibility_contract": map[string]any{
			"schema_version": int64(1), "app_release_id": tag, "app_version": version, "app_build_number": build,
			"backend_mode": "app_only", "environment_contract_version": "desktop-backend-env-v1",
		},
		"environment_contract_version": "desktop-backend-env-v1", "created_at": "2026-12-01T10:00:00Z",
	}
	manifest, refusal := rules.ValidateManifest(doc)
	if refusal != nil {
		t.Fatalf("fixture manifest refused: %s", refusal.Rule)
	}
	return manifest
}

func hex64(c byte) string {
	out := make([]byte, 64)
	for i := range out {
		out[i] = c
	}
	return string(out)
}

func incident(op rules.Operation) rules.Incident {
	return rules.Incident{
		Operation: op, CurrentReleaseID: "v1.2.3+20-macos", TargetReleaseID: "v1.2.2+10-macos", ExpectedGeneration: 7,
		Actor: "release-bot", Reason: "beta crashes on launch",
		IncidentURL:           "https://github.com/BasedHardware/omi/issues/123",
		RequestID:             "https://github.com/BasedHardware/omi/actions/runs/55/attempts/1",
		NormalPathUnavailable: rules.Text{Value: "Codemagic is down", Set: op == rules.Rollout},
	}
}

func betaPointer() rules.StoredPointer {
	return rules.StoredPointer{Exists: true, ReleaseID: "v1.2.3+20-macos", Generation: int64(7), BuildNumber: int64(20)}
}

func TestBreakglassRequestMustBindAnIncidentAndOneActionsAttempt(t *testing.T) {
	t.Parallel()
	if refusal := rules.CheckIncident(incident(rules.Rollback)); refusal != nil {
		t.Fatalf("valid rollback refused: %s", refusal.Rule)
	}
	cases := map[string]func(*rules.Incident){
		"an incident that is not an Omi issue":   func(i *rules.Incident) { i.IncidentURL = "https://github.com/Other/omi/issues/1" },
		"an issue number with a leading zero":    func(i *rules.Incident) { i.IncidentURL = "https://github.com/BasedHardware/omi/issues/01" },
		"a request id that is not an attempt":    func(i *rules.Incident) { i.RequestID = "https://github.com/BasedHardware/omi/actions/runs/55" },
		"a request id with a trailing path":      func(i *rules.Incident) { i.RequestID += "/x" },
		"a blank actor":                          func(i *rules.Incident) { i.Actor = " " },
		"a padded reason":                        func(i *rules.Incident) { i.Reason = " why " },
		"a negative generation":                  func(i *rules.Incident) { i.ExpectedGeneration = -1 },
		"a rollout that does not say why normal": func(i *rules.Incident) { i.Operation = rules.Rollout },
	}
	for name, mutate := range cases {
		i := incident(rules.Rollback)
		mutate(&i)
		if rules.CheckIncident(i) == nil {
			t.Errorf("%s: accepted", name)
		}
	}
	for _, url := range []string{"https://github.com/BasedHardware/omi/discussions/9", "https://github.com/BasedHardware/omi/issues/9#issuecomment-1", "https://github.com/BasedHardware/omi/issues/9/"} {
		i := incident(rules.Rollback)
		i.IncidentURL = url
		if refusal := rules.CheckIncident(i); refusal != nil {
			t.Errorf("%s: refused (%s)", url, refusal.Rule)
		}
	}
}

func TestBreakglassRollbackMovesBetaPausesAdmissionAndIsUsableOnce(t *testing.T) {
	t.Parallel()
	now := time.Date(2026, 12, 10, 12, 0, 0, 0, time.UTC)
	target := manifestFor(t, "v1.2.2+10-macos", "1.2.2", 10, "signed-smoke", "desktop-smoke-result-beta.json")
	emergencyStored := manifestFor(t, "v1.2.2+10-macos", "1.2.2", 10, "emergency", "desktop-smoke-result.json")
	facts := func() rules.BreakglassFacts {
		return rules.BreakglassFacts{Control: control("v1.2.3+20-macos", 20, 4, true), Pointer: betaPointer(), Stored: &target}
	}
	result, refusal := rules.DecideBreakglass(incident(rules.Rollback), facts(), now)
	if refusal != nil {
		t.Fatalf("rollback refused: %s", refusal.Rule)
	}
	if !result.PointerChanged || result.Pointer.ReleaseID != "v1.2.2+10-macos" || result.Generation != 8 || result.Pointer.Channel != rules.Beta {
		t.Errorf("pointer: %+v", result)
	}
	if result.Paused.PromotionEnabled || result.Paused.ControlGeneration != 5 || !result.Paused.UpdatedAt.Equal(now) || result.CreateTarget {
		t.Errorf("admission must be paused in the same decision: %+v", result.Paused)
	}
	cases := []struct {
		name   string
		mutate func(*rules.Incident, *rules.BreakglassFacts)
		want   string
	}{
		{"a request id that was already used", func(_ *rules.Incident, f *rules.BreakglassFacts) { f.AuditExists = true }, "invalid_update_state"},
		{"no admission control", func(_ *rules.Incident, f *rules.BreakglassFacts) { f.Control = nil }, "invalid_update_parameter"},
		{"beta names another release than the caller saw", func(i *rules.Incident, _ *rules.BreakglassFacts) { i.CurrentReleaseID = "v1.2.3+19-macos" }, "invalid_update_release_state"},
		{"beta has no pointer", func(_ *rules.Incident, f *rules.BreakglassFacts) { f.Pointer = rules.StoredPointer{} }, "invalid_update_release_state"},
		{"the pointer generation moved", func(i *rules.Incident, _ *rules.BreakglassFacts) { i.ExpectedGeneration = 6 }, "invalid_update_state"},
		{"the rollback target was never retained", func(_ *rules.Incident, f *rules.BreakglassFacts) { f.Stored = nil }, "invalid_update_precondition"},
		{"the rollback target is an emergency manifest", func(_ *rules.Incident, f *rules.BreakglassFacts) { f.Stored = &emergencyStored }, "invalid_update_state"},
	}
	for _, c := range cases {
		i, f := incident(rules.Rollback), facts()
		c.mutate(&i, &f)
		if _, refusal := rules.DecideBreakglass(i, f, now); refusal == nil || refusal.Refusal.Detail() != c.want {
			t.Errorf("%s: got %v, want %s", c.name, refusal, c.want)
		}
	}
}

func TestBreakglassRolloutNeedsAHigherBuildOnEmergencyEvidence(t *testing.T) {
	t.Parallel()
	now := time.Date(2026, 12, 10, 12, 0, 0, 0, time.UTC)
	emergency := manifestFor(t, "v1.2.4+30-macos", "1.2.4", 30, "emergency", "desktop-smoke-result.json")
	normal := manifestFor(t, "v1.2.4+30-macos", "1.2.4", 30, "signed-smoke", "desktop-smoke-result-beta.json")
	lower := manifestFor(t, "v1.2.1+5-macos", "1.2.1", 5, "emergency", "desktop-smoke-result.json")
	request := func(target string) rules.Incident {
		i := incident(rules.Rollout)
		i.TargetReleaseID = target
		return i
	}
	facts := func(m *rules.Manifest) rules.BreakglassFacts {
		return rules.BreakglassFacts{Control: control("v1.2.3+20-macos", 20, 4, true), Pointer: betaPointer(), Emergency: m}
	}
	result, refusal := rules.DecideBreakglass(request("v1.2.4+30-macos"), facts(&emergency), now)
	if refusal != nil || !result.CreateTarget || result.Pointer.BuildNumber != 30 || result.Generation != 8 || result.Paused.PromotionEnabled {
		t.Fatalf("rollout: %+v %v", result, refusal)
	}
	stored := facts(&emergency)
	stored.Stored = &emergency
	if result, refusal := rules.DecideBreakglass(request("v1.2.4+30-macos"), stored, now); refusal != nil || result.CreateTarget {
		t.Errorf("an identical retained manifest is reused, not created again: %+v %v", result, refusal)
	}
	collided := facts(&emergency)
	collided.Stored = &normal
	cases := []struct {
		name  string
		i     rules.Incident
		facts rules.BreakglassFacts
	}{
		{"no emergency manifest", request("v1.2.4+30-macos"), facts(nil)},
		{"a manifest for another release than the target", request("v1.2.5+31-macos"), facts(&emergency)},
		{"a different manifest already retained under the target", request("v1.2.4+30-macos"), collided},
		{"normal evidence presented as an emergency", request("v1.2.4+30-macos"), facts(&normal)},
		{"a build that is not higher than beta's", request("v1.2.1+5-macos"), facts(&lower)},
	}
	for _, c := range cases {
		if _, refusal := rules.DecideBreakglass(c.i, c.facts, now); refusal == nil {
			t.Errorf("%s: accepted", c.name)
		}
	}
}

func TestStablePromotionReachesOnlyTheMacOSStablePointer(t *testing.T) {
	t.Parallel()
	generation, current := int64(3), "v1.2.3+20-macos"
	valid := rules.Move{Transition: rules.Promote, Platform: rules.MacOS, Channel: rules.Stable, ReleaseID: "v1.2.4+30-macos"}
	if refusal := rules.CheckStablePromotion(valid); refusal != nil {
		t.Fatalf("valid promotion refused: %s", refusal.Rule)
	}
	cases := []struct {
		name   string
		mutate func(*rules.Move)
		want   string
	}{
		{"windows has no pointer", func(m *rules.Move) { m.Platform = rules.Windows }, "invalid_update_target"},
		{"beta is not reachable through the generic route", func(m *rules.Move) { m.Channel = rules.Beta }, "invalid_update_state"},
		{"a blank release id", func(m *rules.Move) { m.ReleaseID = "  " }, "invalid_update_parameter"},
		{"break-glass is not a public operation", func(m *rules.Move) { m.Transition = rules.Breakglass }, "invalid_update_state"},
		{"a repoint without its expectations", func(m *rules.Move) { m.Transition = rules.Repoint }, "invalid_update_state"},
		{"a repoint with only a generation", func(m *rules.Move) { m.Transition, m.ExpectedGeneration = rules.Repoint, &generation }, "invalid_update_state"},
	}
	for _, c := range cases {
		move := valid
		c.mutate(&move)
		if refusal := rules.CheckStablePromotion(move); refusal == nil || refusal.Refusal.Detail() != c.want {
			t.Errorf("%s: got %v, want %s", c.name, refusal, c.want)
		}
	}
	repoint := valid
	repoint.Transition, repoint.ExpectedGeneration, repoint.ExpectedCurrent = rules.Repoint, &generation, &current
	if refusal := rules.CheckStablePromotion(repoint); refusal != nil {
		t.Errorf("a repoint with both expectations is valid: %s", refusal.Rule)
	}
}

func TestPreviewPointerAdvancesByGenerationAndDelistIsCompareAndDelete(t *testing.T) {
	t.Parallel()
	now := time.Date(2026, 12, 10, 12, 0, 0, 0, time.UTC)
	sha, other := "abababababababababababababababababababab", "cdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcd"
	manifest := rules.PreviewManifest{Slug: "new-onboarding", SourceSHA: sha}
	stored := rules.StoredPreviewPointer{Exists: true, Slug: "new-onboarding", SourceSHA: other, Generation: int64(2)}
	two, one := int64(2), int64(1)
	if pointer, changed, refusal := rules.AdvancePreview(rules.StoredPreviewPointer{}, manifest, nil, now); refusal != nil || !changed || pointer.Generation != 1 {
		t.Errorf("first publish: %+v %v %v", pointer, changed, refusal)
	}
	if pointer, changed, refusal := rules.AdvancePreview(stored, manifest, &two, now); refusal != nil || !changed || pointer.Generation != 3 || pointer.SourceSHA != sha {
		t.Errorf("advance: %+v %v %v", pointer, changed, refusal)
	}
	if _, _, refusal := rules.AdvancePreview(stored, manifest, &one, now); refusal == nil || refusal.Refusal != rules.RefusalGeneration {
		t.Errorf("a stale expected generation must be refused: %v", refusal)
	}
	same := stored
	same.SourceSHA = sha
	if _, changed, refusal := rules.AdvancePreview(same, manifest, nil, now); refusal != nil || changed {
		t.Errorf("publishing the current commit again changes nothing: %v %v", changed, refusal)
	}
	if generation, refusal := rules.DelistPreview(stored, "new-onboarding", 2); refusal != nil || generation != 2 {
		t.Errorf("delist: %d %v", generation, refusal)
	}
	if _, refusal := rules.DelistPreview(stored, "new-onboarding", 1); refusal == nil || refusal.Refusal != rules.RefusalGeneration {
		t.Errorf("delist with a stale generation must be refused: %v", refusal)
	}
	if _, refusal := rules.DelistPreview(stored, "other-slug", 2); refusal == nil {
		t.Error("a pointer stored under another slug is malformed")
	}
}

func TestMaintenanceNoticeReplacesTheMacOSBannerUnlessAnUpdateIsRequired(t *testing.T) {
	t.Parallel()
	before := time.Date(2026, 12, 5, 0, 0, 0, 0, time.UTC)
	notice := rules.DefaultNotice()
	banner := rules.Policy{ID: "current", Active: true, Severity: "banner", CTAText: "x", DownloadURL: "https://omi.me"}
	required := banner
	required.Severity = "required"
	if got := rules.OverlayNotice(banner, rules.MacOS, &notice, before); got.ID != notice.ID || got.Severity != "banner" || !got.CanDismiss || !got.HasPlatforms {
		t.Errorf("a notice replaces a banner: %+v", got)
	}
	if got := rules.OverlayNotice(rules.DefaultPolicy(), rules.MacOS, &notice, before); got.ID != notice.ID || !got.Active {
		t.Errorf("a notice replaces no policy: %+v", got)
	}
	if got := rules.OverlayNotice(required, rules.MacOS, &notice, before); got.Severity != "required" {
		t.Errorf("a required update keeps precedence: %+v", got)
	}
	if got := rules.OverlayNotice(banner, rules.Windows, &notice, before); got.ID != "current" {
		t.Errorf("the notice is macOS only: %+v", got)
	}
	if got := rules.OverlayNotice(banner, rules.MacOS, &notice, notice.ShowUntil); got.ID != "current" {
		t.Errorf("a notice at its stop time is over: %+v", got)
	}
	if got := rules.OverlayNotice(banner, rules.MacOS, nil, before); got.ID != "current" {
		t.Errorf("no notice leaves the policy: %+v", got)
	}
}

func TestNoticePayloadMustCarryItsOwnStopAndAMalformedOneIsNoNotice(t *testing.T) {
	t.Parallel()
	if notice, ok := rules.ParseNotice(""); !ok || notice.ID != "maintenance-2026-12-05" {
		t.Errorf("no payload is the default copy: %+v %v", notice, ok)
	}
	full := `{"id":"m-2","title":" T ","body":"B","show_until":"2026-12-20T10:00:00Z","cta_url":"https://status.omi.me"}`
	notice, ok := rules.ParseNotice(full)
	if !ok || notice.ID != "m-2" || notice.Title != "T" || notice.CTAText != "Help Center" || notice.CTAURL != "https://status.omi.me" ||
		!notice.ShowUntil.Equal(time.Date(2026, 12, 20, 10, 0, 0, 0, time.UTC)) {
		t.Errorf("payload: %+v %v", notice, ok)
	}
	bad := map[string]string{
		"not JSON":                    `{`,
		"not an object":               `[1]`,
		"no stop time":                `{"id":"m","title":"T","body":"B"}`,
		"a stop time with no zone":    `{"id":"m","title":"T","body":"B","show_until":"2026-12-20T10:00:00"}`,
		"a blank title":               `{"id":"m","title":" ","body":"B","show_until":"2026-12-20T10:00:00Z"}`,
		"a missing body":              `{"id":"m","title":"T","show_until":"2026-12-20T10:00:00Z"}`,
		"a call to action over http":  `{"id":"m","title":"T","body":"B","show_until":"2026-12-20T10:00:00Z","cta_url":"http://x"}`,
		"a call to action not a text": `{"id":"m","title":"T","body":"B","show_until":"2026-12-20T10:00:00Z","cta_text":5}`,
	}
	for name, payload := range bad {
		if _, ok := rules.ParseNotice(payload); ok {
			t.Errorf("%s: accepted", name)
		}
	}
}

func TestAPointerManifestWithoutAPublicationTimeIsServedByItsCreationTime(t *testing.T) {
	t.Parallel()
	manifest := manifestFor(t, "v1.2.2+10-macos", "1.2.2", 10, "signed-smoke", "desktop-smoke-result-beta.json")
	entry := rules.PointerEntry(rules.PointerRelease{Manifest: manifest}, rules.Stable, rules.SourcePointer)
	if entry.Release.PublishedAt != "2026-12-01T10:00:00Z" || entry.Version.Build != "10" || entry.Version.Version != "1.2.2" {
		t.Errorf("entry: %+v", entry)
	}
	if rules.NeedsRawReleases([]rules.Entry{entry}, rules.BetaSparkleAsset) {
		t.Error("a stable entry never needs the raw release list")
	}
	entry.Channel = rules.Beta
	if !rules.NeedsRawReleases([]rules.Entry{entry}, rules.BetaDMGAsset) {
		t.Error("a beta pointer entry lists no beta-identity asset, so the raw release list is needed")
	}
}

func TestEveryClosedSetListsEachOfItsValuesOnce(t *testing.T) {
	t.Parallel()
	counts := map[string][2]int{
		"Eligibilities": {len(rules.Eligibilities()), 9}, "Devices": {len(rules.Devices()), 5},
		"OfferFaults": {len(rules.OfferFaults()), 4}, "Channels": {len(rules.Channels()), 2},
		"Platforms": {len(rules.Platforms()), 3}, "Sources": {len(rules.Sources()), 6},
		"DownloadOutcomes": {len(rules.DownloadOutcomes()), 3}, "Refusals": {len(rules.Refusals()), 7},
		"Transitions": {len(rules.Transitions()), 3}, "Admissions": {len(rules.Admissions()), 5},
		"Operations": {len(rules.Operations()), 2}, "Fetches": {len(rules.Fetches()), 4},
		"ListSources": {len(rules.ListSources()), 4}, "Misses": {len(rules.Misses()), 3},
		"FetchCauses": {len(rules.FetchCauses()), 7},
	}
	for name, count := range counts {
		if count[0] != count[1] {
			t.Errorf("%s lists %d values, the type has %d", name, count[0], count[1])
		}
	}
	seen := map[string]bool{}
	for _, refusal := range rules.Refusals() {
		if seen[refusal.Detail()] {
			t.Errorf("detail %q is used twice", refusal.Detail())
		}
		seen[refusal.Detail()] = true
	}
}
