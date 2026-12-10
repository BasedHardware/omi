package pilot

import (
	"strings"
	"time"
)

// Device is the client identity a request carries in its X-App-Platform, X-Device-Id-Hash
// and X-App-Version headers, as received.
type Device struct {
	Platform string
	Hash     string
	Version  string
}

// PlatformWrite is the change to users/{uid} that records where the user was last active.
type PlatformWrite struct {
	// Coarse is desktop, mobile or web; OS is the normalized header value.
	Coarse string
	OS     string
}

// DeviceWrite is the upsert of users/{uid}/client_devices/{ID}.
type DeviceWrite struct {
	ID       string
	Platform string
	// Class is the coarse platform; empty when the platform has none (stored as null).
	Class   string
	Version string
}

// PlatformWrite returns the platform write a request's header asks for, or false when the header
// is absent or names no known platform (record_user_platform in backend/database/users.py).
func (d Device) PlatformWrite() (PlatformWrite, bool) {
	os := strings.ToLower(strings.TrimSpace(d.Platform))
	coarse := coarsePlatform(os)
	if coarse == "" {
		return PlatformWrite{}, false
	}
	return PlatformWrite{Coarse: coarse, OS: os}, true
}

// Registration returns the client-device upsert a request asks for, or false when its
// headers do not name a valid device (backend/utils/client_device.py).
func (d Device) Registration() (DeviceWrite, bool) {
	id := d.ClientDeviceID()
	if id == "" {
		return DeviceWrite{}, false
	}
	platform := strings.ToLower(strings.TrimSpace(d.Platform))
	return DeviceWrite{ID: id, Platform: platform, Class: coarsePlatform(platform), Version: strings.TrimSpace(d.Version)}, true
}

// ClientDeviceID is "{platform}_{hash}" for a known platform and an eight-digit lower-case
// hex hash, and empty otherwise.
func (d Device) ClientDeviceID() string {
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

// Fields is the field update for users/{uid}. used is the stored platforms_used
// array; signup and createdAt are the stored signup_platform and created_at, which decide
// whether this request also records the sign-up platform.
func (w PlatformWrite) Fields(now time.Time, exists bool, signup, createdAt any, used []any) map[string]any {
	fields := map[string]any{
		"last_active_platform":       w.Coarse,
		"last_active_os":             w.OS,
		"last_active_at":             now,
		"last_active_at_" + w.Coarse: now,
		"platforms_used":             union(used, w.Coarse),
	}
	if text, isText := signup.(string); exists && isText && text != "" {
		return fields
	}
	fields["signup_platform"] = w.Coarse
	fields["signup_os"] = w.OS
	fields["signup_platform_at"] = now
	if exists && createdAt != nil {
		fields["signup_platform_at"] = createdAt
	}
	return fields
}

// Fields is the merge for users/{uid}/client_devices/{ID}; first is true when the document
// does not exist yet.
func (w DeviceWrite) Fields(now time.Time, first bool) map[string]any {
	fields := map[string]any{"platform": w.Platform, "device_class": nil, "last_seen_at": now}
	if w.Class != "" {
		fields["device_class"] = w.Class
	}
	if w.Version != "" {
		fields["app_version"] = w.Version
	}
	if first {
		fields["first_seen_at"] = now
	}
	return fields
}

// union appends value to a stored array unless it is already there, as ArrayUnion does.
func union(stored []any, value string) []any {
	for _, existing := range stored {
		if existing == value {
			return stored
		}
	}
	return append(append([]any{}, stored...), value)
}
