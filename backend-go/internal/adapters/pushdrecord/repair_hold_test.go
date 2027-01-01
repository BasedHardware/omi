package pushdrecord

import (
	"testing"
	"time"
)

const syntheticHold = `{"version":1,"revision":"7","paths":["users/owner/conversations/capture"]}`

func TestRepairMembership(t *testing.T) {
	members, err := ParseRepairMembership("7", syntheticHold)
	if err != nil || !members.contains("owner", "capture") || members.contains("owner", "other") || members.contains("other", "capture") {
		t.Fatal("membership must match only the exact path")
	}
	for _, raw := range []string{"", syntheticHold, "{}", `{"version":1,"revision":"8","paths":["users/x"]}`} {
		if _, err := ParseRepairMembership("8", raw); err == nil {
			t.Fatal("accepted missing, malformed or stale membership")
		}
	}
}

func TestHeldSealAndLateProducer(t *testing.T) {
	b, s := recordBench(t)
	s.Leases = LeaseSettings{Mode: "serve", ServePercent: "100"}
	var err error
	s.Config.Held, err = ParseRepairMembership("7", syntheticHold)
	if err != nil {
		t.Fatal(err)
	}
	write(t, b, "users/owner", row{"private_cloud_sync_enabled": true})
	fields := row{"record_lane_owner": "batch_live_v1", "private_cloud_sync_enabled": true}
	write(t, b, conversation, fields)
	seal(t, s, RepairHold)
	if len(read(t, b, conversation)) != len(fields) {
		t.Fatal("held seal wrote fields")
	}
	fields[closedField], fields[partialField], fields["finished_at"] = true, row{"generation": int64(3)}, time.Unix(9900, 0)
	write(t, b, conversation, fields)
	begin(t, s, "late", true)
	if _, err := s.Renew(t.Context(), "owner", "capture", "late"); err != nil {
		t.Fatal(err)
	}
	got := read(t, b, conversation)
	if got[closedField] != true || testSessions(t, got)["late"] == nil || b.Exists(t, "batch_pipeline_prod_jobs/"+digest("record-lease-recovery-v1:owner:capture")) {
		t.Fatal("held frame must keep custody without reopening")
	}
}
