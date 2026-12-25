package historygate

import (
	"regexp"
	"strconv"
	"strings"
)

// Version is an app version: major, minor, patch and build.
type Version [4]int

// Client is what the asking client is to the rule.
type Client int

const (
	// ClientOld is an app that cannot word a hidden note, or that does not say its version. It sees everything.
	ClientOld Client = iota
	// ClientReady is an app at or above its minimum version.
	ClientReady
	// ClientOther is not one of the apps: it follows the owner's own devices. The rule applies when
	// ClientOf is ClientReady for one of them.
	ClientOther
)

var versionText = regexp.MustCompile(`^v?([0-9]{1,9})\.([0-9]{1,9})\.([0-9]{1,9})(?:\+([0-9]{1,9}))?(?:[-+].*)?$`)

// ParseVersion reads "1.0.610+1234" or "v0.12.197+12197-macos"; false is not clearly a version.
func ParseVersion(value any) (Version, bool) {
	text, ok := value.(string)
	parts := versionText.FindStringSubmatch(strings.TrimSpace(text))
	if !ok || parts == nil {
		return Version{}, false
	}
	var out Version
	for i, part := range parts[1:] {
		// Only the build can be absent, and nine digits always fit.
		if number, err := strconv.Atoi(part); err == nil {
			out[i] = number
		}
	}
	return out, true
}

func (v Version) atLeast(floor Version) bool {
	for i := range v {
		if v[i] != floor[i] {
			return v[i] > floor[i]
		}
	}
	return true
}

func isApp(platform string) bool {
	switch platform {
	case "ios", "android", "macos", "windows":
		return true
	}
	return false
}

// ClientOf reads the X-App-Platform and X-App-Version headers, or a stored client_devices row's fields.
func ClientOf(s Settings, platform, version any) Client {
	name, isText := platform.(string)
	name = strings.ToLower(strings.TrimSpace(name))
	if !isText || !isApp(name) {
		return ClientOther
	}
	floor, named := s.MinVersion[name]
	asked, ok := ParseVersion(version)
	if named && ok && asked.atLeast(floor) {
		return ClientReady
	}
	return ClientOld
}
