package main

import (
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/voiceproxystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (b *batch) voiceProxy() (apix.Unit, error) {
	if b.docs == nil {
		return voiceproxy.ClientUnit(nil, voiceproxy.ClientKeys{}), nil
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
	return voiceproxy.ClientUnit(prefs, voiceproxy.ClientKeys{Firebase: key("FIREBASE_API_KEY"), Calendar: key("GOOGLE_CALENDAR_API_KEY")}), nil
}
