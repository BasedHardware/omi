package usernotifications

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// DeviceMessage targets one FCM registration.
type DeviceMessage struct {
	Token, Title, Body string
	Data               map[string]string
}

// PushResult distinguishes permanent token loss from a send failure.
type PushResult struct {
	Name       string
	StaleToken bool
}

// PushSender submits one device notification.
type PushSender interface {
	Send(context.Context, apix.Call, DeviceMessage) (PushResult, error)
}
