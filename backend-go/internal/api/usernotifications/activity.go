package usernotifications

import (
	"bytes"
	"context"
	"encoding/json"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ClientActivity carries the normalized client identity observed during authentication.
type ClientActivity struct {
	OS, Platform, DeviceID, Version string
}

// ClientActivityStore tracks platform and device activity after account admission.
type ClientActivityStore interface {
	RecordClientActivity(context.Context, apix.Call, ClientActivity)
}

func withClientActivity(store ClientActivityStore, handle apix.HandlerFunc) apix.HandlerFunc {
	return func(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
		// FastAPI parses JSON syntax before dependencies and validates its fields after them.
		raw := bytes.TrimSpace(in.Body)
		if len(raw) == 0 || json.Valid(raw) {
			client := ClientActivity{
				OS:      strings.ToLower(strings.TrimSpace(in.Header("X-App-Platform"))),
				Version: strings.TrimSpace(in.Header("X-App-Version")),
			}
			client.Platform = activityPlatform(client.OS)
			switch client.OS {
			case "android", "ios", "linux", "macos", "web", "windows":
				hash := strings.ToLower(strings.TrimSpace(in.Header("X-Device-Id-Hash")))
				if len(hash) == 8 && strings.Trim(hash, "0123456789abcdef") == "" {
					client.DeviceID = client.OS + "_" + hash
				}
			}
			store.RecordClientActivity(ctx, call, client)
		}
		return handle(ctx, call, in)
	}
}

func activityPlatform(os string) string {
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
