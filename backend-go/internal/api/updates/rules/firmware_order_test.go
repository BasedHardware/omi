package rules_test

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
)

// The cases of backend/tests/unit/test_firmware_semver_order.py.

func orderedRelease(version, published, url string) rules.Release {
	return rules.Release{
		Tag:         "Omi_CV1_v" + version,
		PublishedAt: published,
		Body:        "<!-- KEY_VALUE_START\nrelease_firmware_version:" + version + "\nKEY_VALUE_END -->",
		Assets:      []rules.Asset{{Name: "ota.zip", URL: url}},
	}
}

func orderedPicks(t *testing.T) map[string]func([]rules.Release) (rules.Release, bool) {
	t.Helper()
	current, ok := rules.ParseFirmwareVersion("3.0.10")
	if !ok {
		t.Fatal("unreadable current version")
	}
	return map[string]func([]rules.Release) (rules.Release, bool){
		"latest": func(r []rules.Release) (rules.Release, bool) {
			return rules.LatestFirmware(r, rules.CV1, current, rules.Caller{Known: true})
		},
		"stable": func(r []rules.Release) (rules.Release, bool) {
			return rules.StableFirmware(r, rules.CV1, "")
		},
	}
}

func TestAHigherFirmwareVersionBeatsALaterPublishedBackport(t *testing.T) {
	t.Parallel()
	releases := []rules.Release{
		orderedRelease("3.0.20", "2026-11-10T00:00:00Z", "backport.zip"),
		orderedRelease("3.1.0", "2026-11-09T00:00:00Z", "line.zip"),
	}
	for name, pick := range orderedPicks(t) {
		if got, ok := pick(releases); !ok || got.Tag != "Omi_CV1_v3.1.0" {
			t.Errorf("%s: picked %q (%v), want Omi_CV1_v3.1.0", name, got.Tag, ok)
		}
	}
}

func TestEqualFirmwareVersionsAreSettledByPublishTime(t *testing.T) {
	t.Parallel()
	older := orderedRelease("3.1.0", "2026-11-09T00:00:00Z", "old.zip")
	newer := orderedRelease("3.1.0", "2026-11-11T00:00:00Z", "new.zip")
	for _, releases := range [][]rules.Release{{older, newer}, {newer, older}} {
		for name, pick := range orderedPicks(t) {
			if got, ok := pick(releases); !ok || got.Assets[0].URL != "new.zip" {
				t.Errorf("%s: picked %v (%v), want new.zip", name, got.Assets, ok)
			}
		}
	}
}

// Python's max() keeps the first of releases equal in both version and publish time.
func TestFirmwareEqualInVersionAndPublishTimeKeepsTheListOrder(t *testing.T) {
	t.Parallel()
	first := orderedRelease("3.1.0", "2026-11-09T00:00:00Z", "first.zip")
	second := orderedRelease("3.1.0", "2026-11-09T00:00:00Z", "second.zip")
	for name, pick := range orderedPicks(t) {
		if got, ok := pick([]rules.Release{first, second}); !ok || got.Assets[0].URL != "first.zip" {
			t.Errorf("%s: picked %v (%v), want first.zip", name, got.Assets, ok)
		}
	}
}
