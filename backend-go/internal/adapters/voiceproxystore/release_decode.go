package voiceproxystore

import (
	"math"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
)

func decodeRelease(fields map[string]any) (voiceproxy.Release, bool, bool) {
	version, versionOK := fields["version"].(string)
	url, urlOK := fields["download_url"].(string)
	signature, signatureOK := fields["ed_signature"].(string)
	published, publishedOK := fields["published_at"].(string)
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

func optionalString(value any) (string, bool) {
	if value == nil {
		return "", true
	}
	text, ok := value.(string)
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
	case string:
		whole, fraction, _ := strings.Cut(strings.TrimSpace(n), ".")
		if strings.Trim(fraction, "0") == "" {
			unsigned := strings.TrimPrefix(strings.TrimPrefix(whole, "+"), "-")
			if strings.Contains(unsigned, "_") {
				if _, err := strconv.ParseUint("0x"+unsigned, 0, 64); err != nil {
					return 0, false
				}
			}
			v, err := strconv.ParseInt(strings.ReplaceAll(whole, "_", ""), 10, 64)
			return v, err == nil && v >= 0
		}
	case bool:
		if n {
			return 1, true
		}
		return 0, true
	}
	return 0, false
}

func releaseFlag(fields map[string]any, name string) (bool, bool) {
	raw, exists := fields[name]
	if !exists {
		return false, true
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
		line, ok := item.(string)
		if !ok {
			return nil, false
		}
		changes = append(changes, line)
	}
	return changes, true
}
