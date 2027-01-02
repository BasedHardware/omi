package main

import (
	"encoding/json"
	"os"
	"testing"
)

func TestSealOwnerPercentMatchesPython(t *testing.T) {
	data, err := os.ReadFile("../../internal/adapters/listenbatch/testdata/seal_owner.json")
	if err != nil {
		t.Fatal(err)
	}
	var shared struct {
		Settings []struct {
			Env     map[string]string `json:"env"`
			Percent float64           `json:"percent"`
		} `json:"settings"`
	}
	if json.Unmarshal(data, &shared) != nil || len(shared.Settings) == 0 {
		t.Fatal("unreadable shared cases")
	}
	for _, c := range shared.Settings {
		for _, key := range []string{"GO_RECORD_SEAL_OWNER_ENABLED", "GO_RECORD_SEAL_OWNER_PERCENT", "GO_RECORD_SEAL", "GO_RECORDING_SHADOW"} {
			t.Setenv(key, c.Env[key])
		}
		if got := sealOwnerPercent(); got != c.Percent {
			t.Errorf("%v gave %v, want %v", c.Env, got, c.Percent)
		}
	}
}
