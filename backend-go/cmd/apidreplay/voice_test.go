package apidreplay

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestVoicePreferences(t *testing.T) {
	records := pythonRecords(t)
	replay(t, "testdata/voice-proxy", voiceUnit, func(deps *apitest.Deps) { deps.RecordsActivity = records })
}
