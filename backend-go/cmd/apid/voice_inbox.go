package main

import (
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/voiceproxystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) voiceInbox() (apix.Unit, error) {
	if b.docs == nil {
		return voiceproxy.Inbox(nil), nil
	}
	return voiceproxy.Inbox(voiceproxystore.LeadAgents{Docs: b.docs, Clock: clock.System{}, Getenv: os.Getenv}), nil
}
