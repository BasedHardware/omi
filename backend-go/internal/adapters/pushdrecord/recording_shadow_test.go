package pushdrecord

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestSealObservesOnlyItsOwnTransition(t *testing.T) {
	b, s := recordBench(t)
	s.Config.RecordingShadow = true
	write(t, b, conversation, row{"record_lane_owner": "batch_live_v1", "record_seal_engine": "python"})
	seal(t, s, NotBatchOwner)
	if read(t, b, conversation)[closedField] == true {
		t.Fatal("sealed another engine's capture")
	}
	write(t, b, conversation, row{"record_lane_owner": "batch_live_v1", "record_seal_engine": "go"})
	seal(t, s, Sealed)
	seal(t, s, Sealed)
	facts, err := s.Docs.ScanGroup(t.Context(), docstore.GroupScan{Collection: "recording_facts", Fields: []string{"conversation_id", "state", "engine"}, Limit: 2})
	if err != nil || len(facts) != 1 || facts[0].Fields["state"] != "sealed" || facts[0].Fields["engine"] != "go" || facts[0].Fields["conversation_id"] != "capture" {
		t.Fatalf("seal observations=%d err=%v", len(facts), err)
	}
}
