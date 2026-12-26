package main

import (
	"github.com/BasedHardware/omi/backend-go/internal/adapters/voiceproxystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (b *batch) voiceProxy() (apix.Unit, error) {
	if b.docs == nil {
		return voiceproxy.Declaration(), nil
	}
	prefs, err := voiceproxystore.NewVoicePrefs(b.docs)
	if err != nil {
		return apix.Unit{}, err
	}
	feed, err := voiceproxystore.NewReleases(b.docs, func() {})
	if err != nil {
		return apix.Unit{}, err
	}
	return voiceproxy.Unit(voiceproxy.Ports{Voices: prefs, Releases: feed, Keys: voiceproxy.ClientKeys{
		Firebase: optionalEnv("FIREBASE_API_KEY"), Calendar: optionalEnv("GOOGLE_CALENDAR_API_KEY"),
	}})
}
