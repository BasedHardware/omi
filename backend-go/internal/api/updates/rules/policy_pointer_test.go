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
		"Fetches":     {len(rules.Fetches()), 4},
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
