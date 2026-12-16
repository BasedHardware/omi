package main

import (
	"encoding/json"
	"net/http"
	"slices"
	"testing"
	"time"
)

func TestBatchComputeRecheckNeverIssuesAGrant(t *testing.T) {
	t.Parallel()
	g, h := packedCompute(t)
	segment := seedGPU(t, g, float64(time.Now().Unix()-60), 1, true)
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
	body := computeJSON(t, batchDeferWire{batchHeartbeatWire: batchHeartbeatWire{batchWireVersion{1}, id}, RetryAfter: 30, Refused: true})
	got := computeRequest(t, h, "defer", body, "token")
	var result struct {
		Disposition string `json:"disposition"`
		Changed     bool   `json:"changed"`
	}
	if err := json.Unmarshal(got.Body.Bytes(), &result); err != nil || got.Code != http.StatusOK || !result.Changed || result.Disposition != "deferred" {
		t.Fatalf("defer = %d %s", got.Code, got.Body)
	}
	check("recheck", id)
	if got := computeRequest(t, h, "defer", body, "token"); got.Code != http.StatusConflict {
		t.Fatalf("stale defer = %d %s", got.Code, got.Body)
	}
	id.Token += "0"
	check("recheck", id)
}
