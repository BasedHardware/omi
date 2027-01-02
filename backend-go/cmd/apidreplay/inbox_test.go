package apidreplay

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/voiceproxystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestVoiceInbox(t *testing.T) {
	t.Parallel()
	records := pythonRecords(t)
	replay(t, unpackCases(t, "voice-inbox"), func(_ *testing.T, e env) apix.Unit {
		return voiceproxy.Inbox(voiceproxystore.LeadAgents{
			Docs: e.Docs, Clock: e.Clock, Getenv: func(name string) string { return e.Variables[name] },
		})
	}, func(deps *apitest.Deps) { deps.RecordsActivity = records })
}
