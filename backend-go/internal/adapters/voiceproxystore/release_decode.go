package voiceproxystore

import (
	"math"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
)

func decodeRelease(fields map[string]any) (voiceproxy.Release, bool, bool) {
	version, versionOK := releaseString(fields["version"])
	url, urlOK := releaseString(fields["download_url"])
	signature, signatureOK := releaseString(fields["ed_signature"])
	published, publishedOK := releaseString(fields["published_at"])
	build, buildOK := buildNumber(fields["build_number"])
	channel, channelOK := optionalString(fields["channel"])
	manual, manualOK := optionalString(fields["manual_download_url"])
	changes, changesOK := changelog(fields)
	live, liveOK := releaseFlag(fields, "is_live")
	critical, criticalOK := releaseFlag(fields, "is_critical")
	valid := versionOK && version != "" && urlOK && url != "" && signatureOK && signature != "" &&
		publishedOK && buildOK && channelOK && manualOK && changesOK && liveOK && criticalOK
	return voiceproxy.Release{
		Version: version, BuildNumber: build, DownloadURL: url, ManualDownloadURL: manual,
		Signature: signature, PublishedAt: published, Channel: channel, Changelog: changes, Critical: critical,
	}, live, valid
}

// Pydantic accepts UTF-8 Firestore byte fields for non-strict strings.
func releaseString(raw any) (string, bool) {
	if b, ok := raw.([]byte); ok {
		return string(b), utf8.Valid(b)
	}
	s, ok := raw.(string)
	return s, ok
}

func optionalString(value any) (string, bool) {
	if value == nil {
		return "", true
	}
	text, ok := releaseString(value)
	return text, ok
}

func buildNumber(raw any) (int64, bool) {
	switch n := raw.(type) {
	case int64:
		return n, n >= 0
	case float64:
		if n >= 0 && n < math.Exp2(63) && math.Trunc(n) == n {
			return int64(n), true
		}
	case []byte:
		return buildNumber(string(n))
	case string:
		whole, fraction, dot := strings.Cut(strings.TrimSpace(n), ".")
		if dot && (fraction == "" || strings.Trim(fraction, "0") != "") {
			return 0, false
		}
		// ParseInt with base 0 validates separators but would treat leading zeros as octal.
		for i, c := range whole {
			if c == '_' && (i == 0 || i+1 == len(whole) || !digit(whole[i-1]) || !digit(whole[i+1])) {
				return 0, false
			}
		}
		v, err := strconv.ParseInt(strings.ReplaceAll(whole, "_", ""), 10, 64)
		return v, err == nil && v >= 0
	case bool:
		if n {
			return 1, true
		}
		return 0, true
	}
	return 0, false
}

func digit(c byte) bool { return c >= '0' && c <= '9' }

func releaseFlag(fields map[string]any, name string) (bool, bool) {
	raw, exists := fields[name]
	if !exists {
		return false, true
	}
	if b, ok := raw.([]byte); ok {
		raw = string(b)
	}
	switch v := raw.(type) {
	case bool:
		return v, true
	case int64:
		return v == 1, v == 0 || v == 1
	case float64:
		return v == 1, v == 0 || v == 1
	case string:
		switch strings.ToLower(v) {
		case "1", "on", "t", "true", "y", "yes":
			return true, true
		case "0", "off", "f", "false", "n", "no":
			return false, true
		}
	}
	return false, false
}

func changelog(fields map[string]any) ([]string, bool) {
	value, exists := fields["changelog"]
	if !exists {
		return nil, true
	}
	items, ok := value.([]any)
	if !ok {
		return nil, false
	}
	changes := make([]string, 0, len(items))
	for _, item := range items {
		line, ok := releaseString(item)
		if !ok {
			return nil, false
		}
		changes = append(changes, line)
	}
	return changes, true
}
