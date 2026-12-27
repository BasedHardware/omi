package voiceproxystore_test

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/voiceproxystore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestLeadAgentSwitchIsReadPerRequest(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	seed(t, b, "users/"+testUID, map[string]any{"lead_agent_key_id": "agent:claude"})
	seed(t, b, "users/"+testUID+"/button_agents/claude", map[string]any{"agent": "claude", "created_at": testClock().Now()})
	var flag string
	store := voiceproxystore.LeadAgents{Docs: b.Store, Clock: testClock(), Getenv: func(name string) string {
		if name != "BUTTON_TO_AGENT_ENABLED" {
			t.Fatalf("unexpected switch %s", name)
		}
		return flag
	}}
	for _, value := range []string{"", " no ", "0", "OFF", "false", "true"} {
		flag = value
		state, err := store.LeadAgentState(t.Context(), apitest.CallForTest(t, testUID))
		enabled := value == "" || value == "true"
		if err != nil || (state.KeyID != nil) != enabled || len(state.HostedAgents) != 2 || !state.HostedAgents[1].Ready {
			t.Fatalf("flag %q: %+v, %v", flag, state, err)
		}
	}
}
