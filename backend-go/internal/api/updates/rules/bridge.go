package rules

import (
	"strconv"
	"strings"
)

// SparkleBridge is the EdDSA key-rotation bridge: the last macOS release signed with the
// previous Sparkle key and the first to embed the current one. An app older than it is
// offered it before anything signed with the current key. The zero value is "no bridge".
type SparkleBridge struct {
	tag   DesktopVersion
	build int
}

// ParseSparkleBridge reads the configured bridge build and release tag. ok is false when they
// are set but do not name one macOS release; the bridge is then off. A build above the tag's
// own would offer clients already on the bridge that same release forever.
func ParseSparkleBridge(build, tag string) (bridge SparkleBridge, ok bool) {
	build, tag = strings.TrimSpace(build), strings.TrimSpace(tag)
	if build == "" && tag == "" {
		return SparkleBridge{}, true
	}
	version, parsed := ParseDesktopTag(tag)
	number, err := strconv.Atoi(build)
	if !parsed || err != nil || !strings.HasSuffix(tag, "-macos") || version.Build != build {
		return SparkleBridge{}, false
	}
	// Shown to the user, so without "+build", as a pointer entry shows it.
	version.Version, _, _ = strings.Cut(version.Version, "+")
	return SparkleBridge{tag: version, build: number}, true
}

// Tag is the bridge's release tag.
func (b SparkleBridge) Tag() string { return b.tag.Tag }

// sparkleClientBuild is the CFBundleVersion of the calling Sparkle app. Sparkle's User-Agent is
// "<app name>/<CFBundleShortVersionString> Sparkle/<version>", e.g. "Omi Beta/0.12.585
// Sparkle/2.9.4": it carries the marketing version, not the build. desktop_auto_release.yml
// derives the build by folding the version's components in base 1000 (0.12.585 is 12585). The
// same fold leaves a bare build number unchanged.
func sparkleClientBuild(userAgent string) (build int, ok bool) {
	for {
		app, version, found := strings.Cut(userAgent, " Sparkle/")
		if !found {
			return 0, false
		}
		if len(version) > 0 && version[0] >= '0' && version[0] <= '9' {
			if n, valid := sparkleBuild(app); valid {
				return n, true
			}
		}
		userAgent = version
	}
}

func sparkleBuild(app string) (build int, ok bool) {
	_, version, found := strings.CutLast(app, "/")
	if !found {
		return 0, false
	}
	components := strings.Split(version, ".")
	if len(components) > 3 {
		return 0, false
	}
	for _, component := range components {
		if component == "" || len(component) > 9 || asciiDigits(component) != len(component) {
			return 0, false
		}
		n, err := strconv.Atoi(component)
		if err != nil {
			return 0, false
		}
		build = build*1000 + n
	}
	return build, true
}

// Offers reports whether a caller must be offered the bridge instead of latest, its channel's
// own feed: a macOS Sparkle app older than the bridge, on a channel already past it. Until then
// latest is signed with the previous key, and a bridge still on Beta must not reach Stable.
func (b SparkleBridge) Offers(platform Platform, userAgent string, latest []AppcastItem) bool {
	if b.build == 0 || platform != MacOS || len(latest) == 0 {
		return false
	}
	if live, err := strconv.Atoi(latest[0].ShortVersion); err != nil || live <= b.build {
		return false
	}
	build, ok := sparkleClientBuild(userAgent)
	return ok && build < b.build
}

// BridgeItems is the bridge release as one app identity's feed, or nothing when the release
// list lacks it or it has no signed archive for that identity. Only an absent
// tag warrants a second lookup, even if the listed release cannot be served.
func BridgeItems(bridge SparkleBridge, identity Channel, raw []Release) ([]AppcastItem, bool) {
	release, ok := rawRelease(raw, bridge.Tag())
	if !ok || release.Draft {
		return nil, ok
	}
	entry := releaseEntry(release, bridge.tag, identity, ParseKeyValues(release.Body))
	items := AppcastItems([]Entry{entry}, identity, raw)
	if len(items) == 0 || trimPy(items[0].EdSignature) == "" {
		return nil, ok
	}
	return items, true
}
