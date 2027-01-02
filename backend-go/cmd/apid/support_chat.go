package main

import (
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/api/supportchat"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) supportChat() (apix.Unit, error) {
	return supportchat.Unit(os.Getenv("INTERCOM_MESSENGER_SECRET"), clock.System{}), nil
}
