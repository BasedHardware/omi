package telemetrystore

import (
	"context"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	"github.com/BasedHardware/omi/backend-go/internal/api/usernotifications"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// NewFeedbackActivity wires the shared activity writer to authenticated telemetry routes.
func NewFeedbackActivity(store usernotifications.ClientActivityStore) telemetry.FeedbackActivity {
	return func(ctx context.Context, call apix.Call, platform, deviceHash, version string) {
		if client, ok := ClientActivity(platform, deviceHash, version); ok {
			store.RecordClientActivity(ctx, call, client)
		}
	}
}

// ClientActivity normalizes the X-App-Platform, X-Device-Id-Hash and X-App-Version
// headers as Python's get_current_user_uid does, and reports whether either the
// platform or the device write applies.
func ClientActivity(platform, deviceHash, version string) (usernotifications.ClientActivity, bool) {
	os := strings.ToLower(strings.TrimSpace(platform))
	coarse := coarsePlatform(os)
	id := clientDeviceID(os, deviceHash)
	if coarse == "" && id == "" {
		return usernotifications.ClientActivity{}, false
	}
	client := usernotifications.ClientActivity{OS: os, Platform: coarse, DeviceID: id}
	if id != "" {
		client.Version = strings.TrimSpace(version)
	}
	return client, true
}
