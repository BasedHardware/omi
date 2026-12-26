package rules

import (
	"slices"
	"strings"
	"unicode"
)

// Channel is a desktop release channel. The set is closed.
type Channel string

// The channels.
const (
	Stable Channel = "stable"
	Beta   Channel = "beta"
)

// Channels lists every Channel, in the order pointers are resolved.
func Channels() []Channel { return []Channel{Stable, Beta} }

// Platform is a desktop platform. The set is closed.
type Platform string

// The platforms.
const (
	MacOS   Platform = "macos"
	Windows Platform = "windows"
	Linux   Platform = "linux"
)

// Platforms lists every Platform.
func Platforms() []Platform { return []Platform{MacOS, Windows, Linux} }

// Source says where a live desktop release came from. The set is closed.
type Source string

// The sources.
const (
	SourcePointerCache   Source = "pointer_cache"
	SourcePointer        Source = "pointer"
	SourcePointerLKG     Source = "pointer_lkg"
	SourceLegacy         Source = "legacy"
	SourceLegacyFallback Source = "legacy_fallback"
	SourceLegacyForced   Source = "legacy_forced"
)

// Sources lists every Source.
func Sources() []Source {
	return []Source{
		SourcePointerCache, SourcePointer, SourcePointerLKG, SourceLegacy, SourceLegacyFallback, SourceLegacyForced,
	}
}

// Asset names that are part of the release contract.
const (
	assetSparkleZip     = "Omi.zip"
	assetDMG            = "omi.dmg"
	assetBetaSparkleZip = "Omi.Beta.zip"
	assetBetaDMG        = "omi-beta.dmg"
	assetWindowsSetup   = "omi-setup.exe"
	assetWindowsFeed    = "latest.yml"
)

// DesktopVersion is what a desktop release tag says.
type DesktopVersion struct {
	// Version is "major.minor.patch+build", or without "+build" for a Windows tag that has none.
	Version string
	// Build is the build number, "0" when the tag has none.
	Build string
	Tag   string
}

type desktopTag struct {
	major, minor, patch, build, platform string
}

// scanDesktopTag matches v?<n>.<n>[.<n>][+<n>]-<platform>[-cm|-auto], ignoring case.
func scanDesktopTag(tag string) (desktopTag, bool) {
	s := dropFinalNewline(tag)
	if rest, ok := cutPrefixFold(s, "v"); ok {
		s = rest
	}
	var t desktopTag
	var ok bool
	if t.major, s, ok = takeDigits(s); !ok {
		return t, false
	}
	if t.minor, s, ok = takeDigitsAfter(s, "."); !ok {
		return t, false
	}
	t.patch, s, _ = takeDigitsAfter(s, ".")
	t.build, s, _ = takeDigitsAfter(s, "+")
	if !strings.HasPrefix(s, "-") {
		return t, false
	}
	s = s[1:]
	for _, platform := range []string{"desktop", "macos", "windows", "linux"} {
		rest, matched := cutPrefixFold(s, platform)
		if !matched {
			continue
		}
		t.platform = platform
		return t, rest == "" || equalFoldExact(rest, "-cm") || equalFoldExact(rest, "-auto")
	}
	return t, false
}

// equalFoldExact reports whether s is exactly want, ignoring case.
func equalFoldExact(s, want string) bool {
	rest, ok := cutPrefixFold(s, want)
	return ok && rest == ""
}

// takeDigits reads one or more decimal digits of any script, as \d does.
func takeDigits(s string) (digits, rest string, ok bool) {
	n := 0
	for _, r := range s {
		if !unicode.IsDigit(r) {
			break
		}
		n += len(string(r))
	}
	return s[:n], s[n:], n > 0
}

func takeDigitsAfter(s, lead string) (digits, rest string, ok bool) {
	if !strings.HasPrefix(s, lead) {
		return "", s, false
	}
	digits, rest, ok = takeDigits(s[len(lead):])
	if !ok {
		return "", s, false
	}
	return digits, rest, true
}

// DesktopTag reports whether a tag is a desktop release tag. The release list cached under
// the desktop key holds exactly the releases this accepts.
func DesktopTag(tag string) bool {
	_, ok := scanDesktopTag(tag)
	return ok
}

// ParseDesktopTag reads a desktop release tag. The patch defaults to 0. Only a Windows tag
// may omit the build number.
func ParseDesktopTag(tag string) (DesktopVersion, bool) {
	t, ok := scanDesktopTag(tag)
	if !ok || (t.build == "" && t.platform != "windows") {
		return DesktopVersion{}, false
	}
	if t.patch == "" {
		t.patch = "0"
	}
	version := t.major + "." + t.minor + "." + t.patch
	if t.build == "" {
		return DesktopVersion{Version: version, Build: "0", Tag: tag}, true
	}
	return DesktopVersion{Version: version + "+" + t.build, Build: t.build, Tag: tag}, true
}

// Entry is one live desktop release in one channel.
type Entry struct {
	Channel         Channel
	Source          Source
	Release         Release
	Version         DesktopVersion
	EdSignature     string
	BetaEdSignature string
	Changelog       []string
	Mandatory       bool
}

// LegacyEntries reads live desktop releases from GitHub release metadata, newest first. A
// release is live when its body says isLive: true; its channel is the body's channel (beta
// when absent or unknown). A Windows release with no isLive key follows GitHub's own state
// instead: every published release is live and the prerelease flag is the channel.
func LegacyEntries(releases []Release, platform Platform) []Entry {
	var entries []Entry
	for _, release := range releases {
		if release.Draft || release.PublishedAt == "" || !legacyTagFor(release.Tag, platform) {
			continue
		}
		version, ok := ParseDesktopTag(release.Tag)
		if !ok {
			continue
		}
		kv := ParseKeyValues(release.Body)
		channel, live := legacyChannel(release, kv, platform)
		if !live {
			continue
		}
		entries = append(entries, releaseEntry(release, version, channel, kv))
	}
	sortEntries(entries)
	return entries
}

// releaseEntry is a GitHub release as an entry of a channel, from its body's metadata.
func releaseEntry(release Release, version DesktopVersion, channel Channel, kv KeyValues) Entry {
	return Entry{
		Channel:         channel,
		Source:          SourceLegacy,
		Release:         release,
		Version:         version,
		EdSignature:     kv.TextOr("edSignature", ""),
		BetaEdSignature: trimPy(kv.TextOr("betaEdSignature", "")),
		Changelog:       kv.Changelog,
		Mandatory:       strings.ToLower(orDefault(kv.TextOr("mandatory", ""), "false")) == "true",
	}
}

func orDefault(value, fallback string) string {
	if value == "" {
		return fallback
	}
	return value
}

func legacyTagFor(tag string, platform Platform) bool {
	p := string(platform)
	return strings.HasSuffix(tag, "-desktop-cm") || strings.HasSuffix(tag, "-"+p+"-cm") ||
		strings.HasSuffix(tag, "-desktop-auto") || strings.HasSuffix(tag, "-"+p)
}

func legacyChannel(release Release, kv KeyValues, platform Platform) (Channel, bool) {
	if platform == Windows && !kv.Has("isLive") {
		if release.Prerelease {
			return Beta, true
		}
		return Stable, true
	}
	if strings.ToLower(kv.TextOr("isLive", "false")) != "true" {
		return "", false
	}
	if strings.ToLower(kv.TextOr("channel", "beta")) == string(Stable) {
		return Stable, true
	}
	return Beta, true
}

func sortEntries(entries []Entry) {
	slices.SortStableFunc(entries, func(a, b Entry) int {
		return strings.Compare(b.Release.PublishedAt, a.Release.PublishedAt)
	})
}

// newestByChannel returns each channel's newest entry; of two with the same timestamp the
// earlier in the list wins.
func newestByChannel(entries []Entry) map[Channel]Entry {
	newest := make(map[Channel]Entry, len(Channels()))
	for _, entry := range entries {
		current, ok := newest[entry.Channel]
		if !ok || entry.Release.PublishedAt > current.Release.PublishedAt {
			newest[entry.Channel] = entry
		}
	}
	return newest
}

// ResolveLive combines channel pointers with the legacy scan. A channel that has a pointer
// uses it. A channel without one takes the newest legacy release of that same channel:
// stable never falls through to beta. The result is newest first.
func ResolveLive(pointers []Entry, missing []Channel, legacy []Entry) []Entry {
	resolved := slices.Clone(pointers)
	byChannel := newestByChannel(legacy)
	for _, channel := range missing {
		if entry, ok := byChannel[channel]; ok {
			entry.Source = SourceLegacyFallback
			resolved = append(resolved, entry)
		}
	}
	sortEntries(resolved)
	return resolved
}

// ForcedLegacy marks a legacy scan as the answer of the kill-switch mode.
func ForcedLegacy(legacy []Entry) []Entry {
	forced := slices.Clone(legacy)
	for i := range forced {
		forced[i].Source = SourceLegacyForced
	}
	return forced
}

// InstallerURL is the manual-download installer of a release for a platform: exactly
// "omi-setup.exe" on Windows and "omi.dmg" elsewhere. Other names are ignored on purpose.
func InstallerURL(release Release, platform Platform) string {
	if platform == Windows {
		return release.assetURL(assetWindowsSetup)
	}
	return release.assetURL(assetDMG)
}

// WindowsFeedURL is the immutable directory holding a Windows release's latest.yml, or "".
func WindowsFeedURL(release Release) string {
	if _, ok := ParseDesktopTag(release.Tag); !ok || !strings.HasSuffix(strings.ToLower(release.Tag), "-windows") {
		return ""
	}
	if !slices.ContainsFunc(release.Assets, func(a Asset) bool { return a.Name == assetWindowsFeed }) {
		return ""
	}
	return "https://github.com/BasedHardware/omi/releases/download/" + release.Tag + "/"
}

// Mismatch names one field on which a channel's pointer and its legacy release disagree.
type Mismatch struct {
	Channel Channel
	// Field is "missing" (no legacy release in the channel), "build", "zip_url" or "dmg_url".
	Field string
}

// PointerMismatches compares each pointer with the newest legacy release of its channel.
// It observes a migration; it never changes what is served.
func PointerMismatches(pointers, legacy []Entry) []Mismatch {
	byChannel := newestByChannel(legacy)
	var out []Mismatch
	for _, pointer := range pointers {
		old, ok := byChannel[pointer.Channel]
		if !ok {
			out = append(out, Mismatch{pointer.Channel, "missing"})
			continue
		}
		if pointer.Version.Build != old.Version.Build {
			out = append(out, Mismatch{pointer.Channel, "build"})
		}
		if pointer.Release.assetURL(assetSparkleZip) != old.Release.assetURL(assetSparkleZip) {
			out = append(out, Mismatch{pointer.Channel, "zip_url"})
		}
		if pointer.Release.assetURL(assetDMG) != old.Release.assetURL(assetDMG) {
			out = append(out, Mismatch{pointer.Channel, "dmg_url"})
		}
	}
	return out
}
