package telemetrystore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/pilot"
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
	device := pilot.Device{Platform: platform, Hash: deviceHash, Version: version}
	platformWrite, trackPlatform := device.PlatformWrite()
	deviceWrite, trackDevice := device.Registration()
	if !trackPlatform && !trackDevice {
		return usernotifications.ClientActivity{}, false
	}
	os := platformWrite.OS
	if trackDevice {
		os = deviceWrite.Platform
	}
	return usernotifications.ClientActivity{
		OS: os, Platform: platformWrite.Coarse, DeviceID: deviceWrite.ID, Version: deviceWrite.Version,
	}, true
}
