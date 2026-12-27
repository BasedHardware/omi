package main

import (
	"github.com/BasedHardware/omi/backend-go/internal/adapters/voiceproxystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (b *batch) voiceInbox() (apix.Unit, error) {
	if b.docs == nil {
		return voiceproxy.Inbox(nil), nil
	}
	store, err := voiceproxystore.NewVoicePrefs(b.docs)
	if err != nil {
		return apix.Unit{}, err
	}
	return voiceproxy.Inbox(store), nil
}
