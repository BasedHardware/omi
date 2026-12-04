package main

import (
	"os"
	"testing"
)

func TestConditionHoldSwitch(t *testing.T) {
	const flag = "GO_BATCH_ENTITLEMENT_CONDITION_HOLD"
	t.Setenv(flag, "")
	if err := os.Unsetenv(flag); err != nil {
		t.Fatal(err)
	}
	cfg, err := loadConfig()
	if err != nil || cfg.TimeOnlyEntitlementHold {
		t.Fatalf("unset switch: timed=%v, err=%v", cfg.TimeOnlyEntitlementHold, err)
	}
	for _, tc := range []struct {
		value string
		timed bool
	}{{"true", false}, {"false", true}} {
		t.Setenv(flag, tc.value)
		cfg, err := loadConfig()
		if err != nil || cfg.TimeOnlyEntitlementHold != tc.timed {
			t.Fatalf("%s=%s: timed=%v, err=%v", flag, tc.value, cfg.TimeOnlyEntitlementHold, err)
		}
	}
	t.Setenv(flag, "invalid")
	if _, err := loadConfig(); err == nil {
		t.Fatal("invalid switch must fail startup")
	}
}

func TestProviderAllowanceWriterDefaultsOff(t *testing.T) {
	const flag = "GO_BATCH_PROVIDER_ALLOWANCE_PARK"
	t.Setenv(flag, "")
	if err := os.Unsetenv(flag); err != nil {
		t.Fatal(err)
	}
	cfg, err := loadConfig()
	if err != nil || cfg.DispatchEntitlementHold {
		t.Fatalf("unset provider switch: enabled=%v, err=%v", cfg.DispatchEntitlementHold, err)
	}
	t.Setenv(flag, "true")
	cfg, err = loadConfig()
	if err != nil || !cfg.DispatchEntitlementHold {
		t.Fatalf("explicit provider switch: enabled=%v, err=%v", cfg.DispatchEntitlementHold, err)
	}
}
