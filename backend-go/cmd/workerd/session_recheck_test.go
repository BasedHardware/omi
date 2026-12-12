package main

import (
	"encoding/json"
	"net/http"
	"slices"
	"testing"
)

func TestBatchComputeRecheckNeverIssuesAGrant(t *testing.T) {
	t.Parallel()
	g, h := packedCompute(t)
	segment := seedGPU(t, g, 100, 1, true)
	pull := computeRequest(t, h, "pull", `{"version":1,"limit":1,"backfill_slots":0,"max_item_seconds":60}`, "token")
	var reply struct {
		Leases []batchLeaseWire `json:"leases"`
	}
	if err := json.Unmarshal(pull.Body.Bytes(), &reply); err != nil || len(reply.Leases) != 1 {
		t.Fatalf("pull = %s, %v", pull.Body, err)
	}
	lease := reply.Leases[0]
	if !lease.Item.RequiresAdmission {
		t.Fatal("session compute must require initial admission")
	}
	check := func(action string, id batchIdentityWire, want ...string) {
		t.Helper()
		body := computeJSON(t, batchAuthorizeWire{batchWireVersion{1}, []batchIdentityWire{id}})
		got := computeRequest(t, h, action, body, "token")
		var result struct {
			Allowed []string `json:"allowed"`
		}
		if err := json.Unmarshal(got.Body.Bytes(), &result); err != nil || got.Code != http.StatusOK || result.Allowed == nil || !slices.Equal(result.Allowed, want) {
			t.Fatalf("%s = %d %s, want %v", action, got.Code, got.Body, want)
		}
	}
	id := lease.batchIdentityWire
	check("recheck", id)
	check("authorize", id, segment)
	check("recheck", id, segment)
	check("recheck", id, segment)
	check("authorize", id)
	id.Token += "0"
	check("recheck", id)
}
