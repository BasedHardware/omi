package finalizationdocs

import (
	"encoding/json"
	"os"
	"testing"
)

// Fail here if the Python plan that lets the resolver skip usage and
// credit reads becomes metered. No catalog lookup on the worker hot path.
func TestBatchFunding(t *testing.T) {
	var catalog struct {
		Plans []struct {
			ID          string `json:"id"`
			Paid        bool   `json:"is_paid"`
			Allocations map[string]struct {
				Limit struct {
					Kind string `json:"kind"`
				} `json:"limit"`
			} `json:"allocations"`
		} `json:"plans"`
	}
	data, err := os.ReadFile("../../../../backend/config/plan_catalog.json")
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(data, &catalog); err != nil {
		t.Fatal(err)
	}
	for _, plan := range catalog.Plans {
		if plan.ID == "unlimited_v2" && plan.Paid && plan.Allocations["transcription"].Limit.Kind == "unlimited" {
			return
		}
	}
	t.Fatal("no evidence for unlimited paid transcription")
}
