package main

import (
	"strings"
	"testing"
)

func TestLiveCustodyIsRefusedUntilProducerProofCoversPushd(t *testing.T) {
	t.Parallel()
	for _, coverage := range []string{"", "pusher", "pushd", "pusher,pushd,other", "pusher pushd"} {
		var a adapterConfig
		err := a.readCustody(env(custodyEnv(map[string]string{producerProofCoverageKey: coverage})))
		if err == nil || !strings.Contains(err.Error(), producerProofCoverageKey) {
			t.Errorf("coverage %q: %v", coverage, err)
		}
	}
	for _, coverage := range []string{"pusher,pushd", " pushd , pusher "} {
		var a adapterConfig
		if err := a.readCustody(env(custodyEnv(map[string]string{producerProofCoverageKey: coverage}))); err != nil {
			t.Errorf("coverage %q: %v", coverage, err)
		}
	}
}

func TestLiveCustodyRefusesPythonCustodyFlagsItDoesNotPort(t *testing.T) {
	t.Parallel()
	for key, value := range map[string]string{
		"AUDIO_CUSTODY_FRAMED_PERCENT":              "5",
		"AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED": "true",
		"LIVE_PRIVACY_LEASE":                        "serve",
		"PUSHER_STORAGE_PCM_BUDGET_MB":              "512",
		"PUSHER_RECORD_CLOSE_NOTIFY_ENABLED":        "true",
	} {
		var a adapterConfig
		err := a.readCustody(env(custodyEnv(map[string]string{key: value})))
		if err == nil || !strings.Contains(err.Error(), key) {
			t.Errorf("%s=%s: %v", key, value, err)
		}
	}
	// Python's production values (prod_omi_pusher_values.yaml) are accepted, and an
	// unparseable number is refused rather than read as zero.
	var a adapterConfig
	if err := a.readCustody(env(custodyEnv(map[string]string{
		"AUDIO_CUSTODY_FRAMED_PERCENT": "0", "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED": "false",
		"LIVE_PRIVACY_LEASE": "shadow", "PUSHER_STORAGE_PCM_BUDGET_MB": "0", "PUSHER_RECORD_CLOSE_NOTIFY_ENABLED": "false",
	}))); err != nil {
		t.Fatalf("production values refused: %v", err)
	}
	if err := a.readCustody(env(custodyEnv(map[string]string{"PUSHER_STORAGE_PCM_BUDGET_MB": "lots"}))); err == nil {
		t.Fatal("unparseable PCM budget accepted")
	}
}

func TestLiveCustodyIsRefusedUnlessDurableProjectionDebtIsExplicitlyOff(t *testing.T) {
	t.Parallel()
	for value, ok := range map[string]bool{
		"": false, "1": false, "true": false, "on": false, "nonsense": false,
		"0": true, "false": true, " OFF ": true,
	} {
		var a adapterConfig
		err := a.readCustody(env(custodyEnv(map[string]string{projectionDebtDurableKey: value})))
		if ok != (err == nil) || (!ok && !strings.Contains(err.Error(), projectionDebtDurableKey)) {
			t.Errorf("%s=%q: %v", projectionDebtDurableKey, value, err)
		}
	}
	// Unset is on in Python, so it is refused too.
	values := custodyEnv(nil)
	delete(values, projectionDebtDurableKey)
	var a adapterConfig
	if err := a.readCustody(env(values)); err == nil || !strings.Contains(err.Error(), projectionDebtDurableKey) {
		t.Fatalf("durable projection debt unset: %v", err)
	}
}

func TestShadowAndCustodyOffNeverReadTheCoverageKey(t *testing.T) {
	t.Parallel()
	// The coverage key gates only live custody: shadow pods and custody-off pods start without it.
	if _, err := readConfig(env(map[string]string{producerProofCoverageKey: "nonsense"})); err != nil {
		t.Fatalf("shadow refused on coverage key: %v", err)
	}
}
