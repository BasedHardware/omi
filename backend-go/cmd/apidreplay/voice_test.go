package apidreplay

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/voiceproxystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestVoicePreferences(t *testing.T) {
	records := pythonRecords(t)
	replay(t, "testdata/voice-proxy", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		prefs, err := voiceproxystore.NewVoicePrefs(e.Docs)
		if err != nil {
			t.Fatal(err)
		}
		return voiceproxy.Preferences(prefs)
	}, func(deps *apitest.Deps) { deps.RecordsActivity = records })
}
