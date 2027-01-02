package main

import (
	"encoding/json"
	"os"
	"strings"
	"testing"
)

func TestLiveCustodyRefusesPythonCustodyFlagsItDoesNotPort(t *testing.T) {
	t.Parallel()
	for key, value := range map[string]string{
		"AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED": "true",
		"LIVE_PRIVACY_LEASE":                        "serve",
	} {
		var a adapterConfig
		err := a.readCustody(env(custodyEnv(map[string]string{key: value})))
		if err == nil || !strings.Contains(err.Error(), key) {
			t.Errorf("%s=%s: %v", key, value, err)
		}
	}
	// Python's production values (prod_omi_pusher_values.yaml) are accepted, including disabled options.
	var a adapterConfig
	if err := a.readCustody(env(custodyEnv(map[string]string{
		"AUDIO_CUSTODY_FRAMED_PERCENT": "0", "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED": "false",
		"LIVE_PRIVACY_LEASE": "shadow", "PUSHER_STORAGE_PCM_BUDGET_MB": "0", "PUSHER_RECORD_CLOSE_NOTIFY_ENABLED": "false",
	}))); err != nil {
		t.Fatalf("production values refused: %v", err)
	}

}

func TestRegionalRawLiveOptInLiftsOnlyItsOwnGate(t *testing.T) {
	t.Parallel()
	values := custodyEnv(map[string]string{
		"PUSHD_REGIONAL_RAW_LIVE":                   "on",
		"AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED": "true",
		"BUCKET_AUDIO_CANONICAL_REGIONAL":           "regional",
		"AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT": "25",
	})
	var a adapterConfig
	if err := a.readCustody(env(values)); err != nil {
		t.Fatalf("regional opt-in refused: %v", err)
	}
	if a.regionalBucket != "regional" || a.regionalPercent != 25 {
		t.Fatal("regional routing configuration lost")
	}
	for key, value := range map[string]string{
		"BUCKET_AUDIO_CANONICAL_REGIONAL": "private",
		"BUCKET_AUDIO_DERIVED":            "regional",
		"PUSHD_REGIONAL_RAW_LIVE":         "off",
		"LIVE_PRIVACY_LEASE":              "serve",
	} {
		old := values[key]
		values[key] = value
		if err := a.readCustody(env(values)); err == nil {
			t.Errorf("accepted %s=%q", key, value)
		}
		values[key] = old
	}
	for _, pct := range []string{"0", "NaN", "101", "bad"} {
		values["AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT"] = pct
		if err := a.readCustody(env(values)); err != nil || a.regionalBucket != "regional" || a.regionalPercent != 0 {
			t.Fatalf("percent %q should preserve discovery only, err=%v", pct, err)
		}
	}
	values["AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED"] = "false"
	if err := a.readCustody(env(values)); err != nil || a.regionalBucket != "" {
		t.Fatalf("Python switch off must disable raw-live reservations, err=%v", err)
	}
}

func TestCloseNotifyMatchesPython(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("testdata/negotiation.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Env    map[string]string `json:"env"`
		Framed map[string]bool   `json:"framed"`
		Users  map[string]bool   `json:"users"`
	}
	if err = json.Unmarshal(data, &cases); err != nil || len(cases) == 0 {
		t.Fatal(err)
	}
	for _, tc := range cases {
		var a adapterConfig
		if err = a.readCustody(env(custodyEnv(tc.Env))); err != nil {
			t.Fatal(err)
		}
		for uid, want := range tc.Framed {
			if got := a.framedPack(uid); got != want {
				t.Errorf("framed %v uid %s got %v, Python %v", tc.Env, uid, got, want)
			}
		}
		for uid, want := range tc.Users {
			if got := a.closeNotify != nil && a.closeNotify(uid); got != want {
				t.Errorf("%v uid %s got %v, Python %v", tc.Env, uid, got, want)
			}
		}
	}
}
