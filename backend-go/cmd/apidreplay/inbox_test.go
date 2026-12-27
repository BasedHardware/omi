package apidreplay

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/voiceproxystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestVoiceInbox(t *testing.T) {
	records := pythonRecords(t)
	replay(t, unpackCases(t, "voice-inbox"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		store, err := voiceproxystore.NewVoicePrefs(e.Docs)
		if err != nil {
			t.Fatal(err)
		}
		return voiceproxy.Inbox(store)
	}, func(deps *apitest.Deps) { deps.RecordsActivity = records })
}
