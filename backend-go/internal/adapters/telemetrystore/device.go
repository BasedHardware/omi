package telemetrystore

import "strings"

// clientDevice is the client identity a request carries in its X-App-Platform, X-Device-Id-Hash
// and X-App-Version headers, as received.
type clientDevice struct {
	Platform string
	Hash     string
	Version  string
}

// platformWrite is the change to users/{uid} that records where the user was last active.
type platformWrite struct {
	// Coarse is desktop, mobile or web; OS is the normalized header value.
	Coarse string
	OS     string
}

// deviceWrite is the upsert of users/{uid}/client_devices/{ID}.
type deviceWrite struct {
	ID       string
	Platform string
	Version  string
}

// platform returns the platform write a request's header asks for, or false when the header
// is absent or names no known platform (record_user_platform in backend/database/users.py).
func (d clientDevice) platform() (platformWrite, bool) {
	os := strings.ToLower(strings.TrimSpace(d.Platform))
	coarse := coarsePlatform(os)
	if coarse == "" {
		return platformWrite{}, false
	}
	return platformWrite{Coarse: coarse, OS: os}, true
}

// registration returns the client-device upsert a request asks for, or false when its
// headers do not name a valid device (backend/utils/client_device.py).
func (d clientDevice) registration() (deviceWrite, bool) {
	id := d.id()
	if id == "" {
		return deviceWrite{}, false
	}
	platform := strings.ToLower(strings.TrimSpace(d.Platform))
	return deviceWrite{ID: id, Platform: platform, Version: strings.TrimSpace(d.Version)}, true
}

// id is "{platform}_{hash}" for a known platform and an eight-digit lower-case
// hex hash, and empty otherwise.
func (d clientDevice) id() string {
	platform := strings.ToLower(strings.TrimSpace(d.Platform))
	hash := strings.ToLower(strings.TrimSpace(d.Hash))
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
