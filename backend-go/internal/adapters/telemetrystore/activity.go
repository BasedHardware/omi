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
		device := pilot.Device{Platform: platform, Hash: deviceHash, Version: version}
		platformWrite, trackPlatform := device.PlatformWrite()
		deviceWrite, trackDevice := device.Registration()
		if trackPlatform || trackDevice {
			os := platformWrite.OS
			if trackDevice {
				os = deviceWrite.Platform
			}
			store.RecordClientActivity(ctx, call, usernotifications.ClientActivity{
				OS: os, Platform: platformWrite.Coarse, DeviceID: deviceWrite.ID, Version: deviceWrite.Version,
			})
		}
	}
}
