package telemetrystore

import "strings"

func clientDeviceID(platform, hash string) string {
	hash = strings.ToLower(strings.TrimSpace(hash))
	switch platform {
	case "android", "ios", "linux", "macos", "web", "windows":
	default:
		return ""
	}
	if len(hash) != 8 || strings.Trim(hash, "0123456789abcdef") != "" {
		return ""
	}
	return platform + "_" + hash
}

func coarsePlatform(os string) string {
	switch os {
	case "macos", "mac", "mac os x", "windows", "win32", "desktop":
		return "desktop"
	case "ios", "iphone os", "android", "mobile":
		return "mobile"
	case "web", "browser":
		return "web"
	default:
		return ""
	}
}
