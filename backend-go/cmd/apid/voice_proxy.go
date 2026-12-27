package main

import (
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/voiceproxystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (b *batch) voiceProxy() (apix.Unit, error) {
	if b.docs == nil {
		return voiceproxy.DesktopUnit(nil, voiceproxy.ClientKeys{}, nil), nil
	}
	prefs, err := voiceproxystore.NewVoicePrefs(b.docs)
	if err != nil {
		return apix.Unit{}, err
	}
	key := func(name string) *string {
		if v, ok := os.LookupEnv(name); ok {
			return &v
		}
		return nil
	}
	return voiceproxy.DesktopUnit(prefs, voiceproxy.ClientKeys{Firebase: key("FIREBASE_API_KEY"), Calendar: key("GOOGLE_CALENDAR_API_KEY")}, voiceproxystore.PublicReleases{Docs: b.docs}), nil
}
