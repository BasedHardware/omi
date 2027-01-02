package rules_test

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
)

// These tests answer whole requests from the rules alone, in the order the handlers will
// call them, and compare with what the Python routes answered for the same releases.

type answer struct {
	Status       int            `json:"status"`
	Detail       string         `json:"detail"`
	Body         map[string]any `json:"body"`
	Text         *string        `json:"text"`
	Digest       *digest        `json:"digest"`
	CacheControl string         `json:"cache_control"`
}

type firmwareCase struct {
	Name     string            `json:"name"`
	Route    string            `json:"route"`
	Releases int               `json:"releases"`
	Headers  map[string]string `json:"headers"`
	UID      *string           `json:"uid"`
	Params   map[string]any    `json:"params"`
	Want     answer            `json:"want"`
}

func releasesOf(v vectors, index int) []rules.Release {
	var releases []rules.Release
	for _, release := range v.ReleaseSets[index] {
		releases = append(releases, release.release())
	}
	return releases
}

func nullable(t rules.Text) any {
	if !t.Set {
		return nil
	}
	return t.Value
}

func offerBody(offer rules.Offer) map[string]any {
	var changelog any = ""
	if offer.HasChangelog {
		changelog = toAny(offer.Changelog)
	}
	return map[string]any{
		"version": nullable(offer.Version), "min_version": nullable(offer.MinVersion),
		"min_app_version": nullable(offer.MinAppVersion), "min_app_version_code": nullable(offer.MinAppVersionCode),
		"zip_url": offer.URL, "draft": false, "ota_update_steps": toAny(offer.Steps),
		"is_legacy_secure_dfu": offer.LegacySecureDFU, "changelog": changelog,
	}
}

func toAny(items []string) []any {
	out := make([]any, len(items))
	for i, item := range items {
		out[i] = item
	}
	return out
}

func serveFirmware(d rules.Device, release rules.Release, found bool, none string) answer {
	if !found {
		return answer{Status: 404, Detail: none}
	}
	offer, fault := rules.FirmwareOffer(d, release)
	switch fault {
	case rules.OfferOK:
		return answer{Status: 200, Body: offerBody(offer)}
	case rules.OfferNoBin:
		return answer{Status: 500, Detail: "No firmware .bin file found in the selected release"}
	case rules.OfferNoOTAZip:
		return answer{Status: 500, Detail: "No OTA zip found in the selected release"}
	case rules.OfferNoURL:
		return answer{Status: 500, Detail: "Essential release information (download URL) missing"}
	}
	return answer{Status: 500}
}

func answerFirmware(c firmwareCase, releases []rules.Release) answer {
	param := func(name string) string { return text(c.Params[name]) }
	device, ok := rules.DeviceFor(param("device_model"))
	if !ok {
		return answer{Status: 404, Detail: "Device not found"}
	}
	var current, target rules.Version
	if c.Route == "latest" {
		if current, ok = rules.ParseFirmwareVersion(param("firmware_revision")); !ok {
			return answer{Status: 400, Detail: "Could not determine current firmware version"}
		}
	}
	if c.Route == "version" {
		if target, ok = rules.ParseFirmwareVersion(param("version")); !ok {
			return answer{Status: 400, Detail: "Could not parse requested firmware version"}
		}
	}
	if len(releases) == 0 {
		return answer{Status: 404, Detail: "No releases found for the repository"}
	}
	switch c.Route {
	case "latest":
		uidHash := ""
		if c.UID != nil && rules.NeedsUID(releases, device, param("device_id")) {
			sum := sha256.Sum256([]byte(*c.UID))
			uidHash = hex.EncodeToString(sum[:])
		}
		caller := callerFor(param("device_id"), true, uidHash, rules.AppChannel(c.Headers["X-Omi-App-Channel"]), param("bootloader_sha256"))
		release, found := rules.LatestFirmware(releases, device, current, caller)
		return serveFirmware(device, release, found, "No suitable firmware update found for your device version.")
	case "stable":
		release, found := rules.StableFirmware(releases, device, param("bootloader_sha256"))
		return serveFirmware(device, release, found, "No stable firmware found for your device.")
	}
	release, found := rules.FirmwareByVersion(releases, device, target, param("bootloader_sha256"))
	return serveFirmware(device, release, found, "Requested firmware version not found for your device.")
}

func TestFirmwareRoutesAnswerAsPythonForEveryDeviceVersionAndCaller(t *testing.T) {
	t.Parallel()
	v := load(t)
	for _, c := range v.Firmware {
		got := answerFirmware(c, releasesOf(v, c.Releases))
		if got.Status != c.Want.Status || got.Detail != c.Want.Detail || !sameJSON(t, got.Body, c.Want.Body) {
			t.Errorf("%s:\n got  %d %q %v\n want %d %q %v", c.Name, got.Status, got.Detail, got.Body, c.Want.Status, c.Want.Detail, c.Want.Body)
		}
	}
}

type desktopCase struct {
	Name     string                     `json:"name"`
	Route    string                     `json:"route"`
	Releases int                        `json:"releases"`
	Pointers map[string]json.RawMessage `json:"pointers"`
	Mode     string                     `json:"mode"`
	Params   map[string]any             `json:"params"`
	Want     answer                     `json:"want"`
}

func channelOf(value any) rules.Channel { return rules.Channel(text(value)) }

// liveEntries resolves the live releases of a platform as the handler will: pointers for
// macOS unless the kill switch forces the legacy scan, legacy for a channel with no pointer.
func liveEntries(t *testing.T, c desktopCase, platform rules.Platform, raw []rules.Release) []rules.Entry {
	t.Helper()
	legacy := rules.LegacyEntries(raw, platform)
	if strings.EqualFold(c.Mode, "legacy") {
		return rules.ForcedLegacy(legacy)
	}
	var pointers []rules.Entry
	var missing []rules.Channel
	for _, channel := range rules.Channels() {
		doc, ok := c.Pointers[string(channel)]
		if !ok || platform != rules.MacOS {
			missing = append(missing, channel)
			continue
		}
		manifest, refusal := rules.ValidateManifest(document(t, doc))
		if refusal != nil {
			t.Fatalf("%s: pointer manifest refused: %v", c.Name, refusal)
		}
		pointers = append(pointers, rules.PointerEntry(rules.PointerRelease{Manifest: manifest}, channel, rules.SourcePointer))
	}
	return rules.ResolveLive(pointers, missing, legacy)
}

func landing(download rules.Download, outcome rules.DownloadOutcome, platform rules.Platform, requested rules.Channel, notice string) answer {
	switch outcome {
	case rules.DownloadFound:
		page := rules.DownloadLanding(download, platform, notice)
		return answer{Status: 200, Text: &page}
	case rules.DownloadNoLive:
		return answer{Status: 404, Detail: "No live desktop releases found for platform: " + string(platform)}
	case rules.DownloadNoInstaller:
		return answer{Status: 404, Detail: "No installer found for platform " + string(platform) + ", channel: " + string(requested)}
	}
	return answer{Status: 500}
}

func answerDesktop(t *testing.T, c desktopCase, raw []rules.Release) answer {
	t.Helper()
	platform := rules.Platform(text(c.Params["platform"]))
	if c.Route == "feed" || c.Route == "download_windows" {
		platform = rules.Windows
	}
	entries := liveEntries(t, c, platform, raw)
	channel := channelOf(c.Params["channel"])
	switch c.Route {
	case "appcast":
		if len(entries) == 0 {
			return answer{Status: 404, Detail: "No desktop releases found for platform: " + string(platform)}
		}
		xml := rules.AppcastXML(rules.AppcastItems(entries, channelOf(c.Params["identity"]), raw), platform)
		return answer{Status: 200, Text: &xml, CacheControl: "max-age=300"}
	case "download_latest", "download_beta":
		identity := channelOf(c.Params["identity"])
		if c.Route == "download_beta" {
			channel, identity = rules.Beta, rules.Beta
		}
		download, outcome := rules.LatestDownload(entries, platform, channel, identity, raw)
		served, _ := rules.EffectiveIdentity(channel, identity)
		return landing(download, outcome, platform, served, "")
	case "download_windows":
		download, outcome := rules.WindowsDownload(entries, channel)
		return landing(download, outcome, rules.Windows, channel, rules.WindowsNotice(channel, download.Served, entries))
	}
	feed, ok := rules.WindowsFeed(entries, channel)
	if !ok {
		return answer{Status: 404, Detail: "No Windows update feed found for channel: " + string(channel)}
	}
	return answer{Status: 200, CacheControl: "no-store", Body: map[string]any{
		"requested_channel": string(feed.Requested), "served_channel": string(feed.Served),
		"version": feed.Version, "feed_url": feed.URL,
	}}
}

func TestDesktopRoutesAnswerAsPythonForEveryPlatformChannelAndIdentity(t *testing.T) {
	t.Parallel()
	v := load(t)
	for _, c := range v.Desktop {
		got := answerDesktop(t, c, releasesOf(v, c.Releases))
		want := c.Want
		ok := got.Status == want.Status && got.Detail == want.Detail && sameJSON(t, got.Body, want.Body)
		if ok && want.CacheControl != "" {
			ok = got.CacheControl == want.CacheControl
		}
		if ok && want.Text != nil {
			ok = got.Text != nil && *got.Text == *want.Text
		}
		if ok && want.Digest != nil {
			ok = got.Text != nil && want.Digest.matches(*got.Text)
		}
		if !ok {
			gotText := ""
			if got.Text != nil && want.Text != nil {
				gotText = "\n got text:\n" + *got.Text + "\n want text:\n" + *want.Text
			}
			t.Errorf("%s: got %d %q %v, want %d %q %v%s", c.Name, got.Status, got.Detail, got.Body, want.Status, want.Detail, want.Body, gotText)
		}
	}
}

func TestChangelogBecomesTypedChangesAsPython(t *testing.T) {
	t.Parallel()
	for _, c := range load(t).Changes {
		got := rules.Changes(c.Changelog, c.Body)
		if len(got) != len(c.Changes) {
			t.Errorf("%v / %q: %v, Python %v", c.Changelog, c.Body, got, c.Changes)
			continue
		}
		for i, change := range got {
			if change.Type != c.Changes[i]["type"] || change.Message != c.Changes[i]["message"] {
				t.Errorf("%v / %q: %v, Python %v", c.Changelog, c.Body, got, c.Changes)
			}
		}
	}
}

func TestDownloadLandingPageIsPythonsPageByteForByte(t *testing.T) {
	t.Parallel()
	for _, c := range load(t).Landing {
		download := rules.Download{URL: c.URL, Version: c.Version, Served: rules.Channel(c.Channel)}
		got := rules.DownloadLanding(download, rules.Platform(c.Platform), c.Notice)
		if c.HTML != nil && got != *c.HTML {
			t.Errorf("%s/%s: page differs from Python:\n%s", c.Platform, c.Channel, firstDifference(got, *c.HTML))
		}
		if !c.Digest.matches(got) {
			t.Errorf("%s/%s version=%q notice=%v: digest differs from Python", c.Platform, c.Channel, c.Version, c.Notice != "")
		}
	}
}

func firstDifference(got, want string) string {
	n := 0
	for n < len(got) && n < len(want) && got[n] == want[n] {
		n++
	}
	from := max(0, n-60)
	return "at byte " + hex.EncodeToString([]byte{byte(n >> 8), byte(n)}) + ": got ..." + got[from:min(len(got), n+60)] +
		"... want ..." + want[from:min(len(want), n+60)] + "..."
}

func TestWindowsChannelSelection(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name         string
		requested    rules.Channel
		beta, stable string
		served       rules.Channel
		notice       bool
	}{
		{"promoted", rules.Beta, "1.0.35", "1.0.38", rules.Stable, false},
		{"numeric patch", rules.Beta, "1.0.9", "1.0.10", rules.Stable, false},
		{"new beta", rules.Beta, "1.0.10", "1.0.9", rules.Beta, false},
		{"no beta", rules.Beta, "", "1.0.38", rules.Stable, true},
		{"stable", rules.Stable, "1.0.39", "1.0.38", rules.Stable, false},
		{"only beta", rules.Beta, "1.0.39", "", rules.Beta, false},
		{"stable without installer", rules.Stable, "1.0.39", "", rules.Beta, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			entries := rules.LegacyEntries([]rules.Release{
				windowsRelease(tc.beta, true, "2026-12-28"),
				windowsRelease(tc.stable, false, "2026-12-27"),
			}, rules.Windows)
			want := tc.stable
			if tc.served == rules.Beta {
				want = tc.beta
			}
			download, outcome := rules.WindowsDownload(entries, tc.requested)
			if outcome != rules.DownloadFound || download.Served != tc.served || download.Version != want || download.URL != "https://example.org/"+want {
				t.Errorf("download = %+v, outcome %v", download, outcome)
			}
			if notice := rules.WindowsNotice(tc.requested, download.Served, entries); (notice != "") != tc.notice {
				t.Errorf("unexpected notice %q", notice)
			}
			feed, ok := rules.WindowsFeed(entries, tc.requested)
			if tc.requested == rules.Stable && tc.stable == "" {
				if ok {
					t.Errorf("stable leaked beta feed %+v", feed)
				}
				return
			}
			if !ok || feed.Requested != tc.requested || feed.Served != tc.served || feed.Version != want || !strings.HasSuffix(feed.URL, "/v"+want+"-windows/") {
				t.Errorf("feed = %+v, found %v", feed, ok)
			}
		})
	}
}

func windowsRelease(version string, beta bool, date string) rules.Release {
	return rules.Release{
		Tag: "v" + version + "-windows", Prerelease: beta, PublishedAt: date,
		Assets: []rules.Asset{{Name: "latest.yml"}, {Name: "omi-setup.exe", URL: "https://example.org/" + version}},
	}
}

func TestWindowsSelectsUsableReleasesPerAsset(t *testing.T) {
	t.Parallel()
	beta := windowsRelease("1.0.40", true, "2026-12-28")
	beta.Assets = beta.Assets[:1]
	stable := windowsRelease("1.0.41", false, "2026-12-27")
	stable.Assets = stable.Assets[1:]
	entries := rules.LegacyEntries([]rules.Release{beta, stable, windowsRelease("1.0.38", false, "2026-12-26")}, rules.Windows)
	if feed, ok := rules.WindowsFeed(entries, rules.Beta); !ok || feed.Version != "1.0.40" {
		t.Errorf("feed = %+v", feed)
	}
	download, outcome := rules.WindowsDownload(entries, rules.Beta)
	if outcome != rules.DownloadFound || download.Version != "1.0.41" || rules.WindowsNotice(rules.Beta, download.Served, entries) != "" {
		t.Errorf("download = %+v", download)
	}
}
