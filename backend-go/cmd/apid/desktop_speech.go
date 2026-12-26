package main

import (
	"os"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/voiceproxystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) desktopSpeech() (apix.Unit, error) {
	if b.docs == nil {
		return voiceproxy.Synthesis(nil, nil, "", userstail.BYOKHeaders()), nil
	}
	prefs, err := voiceproxystore.NewVoicePrefs(b.docs)
	if err != nil {
		return apix.Unit{}, err
	}
	provider := "gemini"
	if raw, ok := os.LookupEnv("TTS_PROVIDER"); ok {
		provider = strings.ToLower(strings.TrimSpace(raw))
	}
	name := "GEMINI_API_KEY"
	if provider == "legacy" {
		name = "OPENAI_API_KEY"
	}
	speech := voiceproxystore.NewSpeech(prefs, b.redis, clock.System{}, provider == "legacy", strings.TrimSpace(os.Getenv(name)), nil)
	return voiceproxy.Synthesis(prefs, speech, provider, userstail.BYOKHeaders()), nil
}
