package gatewaypolicy

import (
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/gatewaypolicy/rules"
)

func lookupFrom(values map[string]string) Lookup {
	return func(name string) (string, bool) {
		value, set := values[name]
		return value, set
	}
}

func TestParseSwitches(t *testing.T) {
	config := loadCompiled(t).Config()
	switches, err := ParseSwitches(config, lookupFrom(map[string]string{
		EnvDreamOnDemand:         " TRUE ",
		EnvOutlineExplicitCache:  "off",
		EnvBackgroundFlexRetry:   "0",
		EnvBackgroundOutlineFlex: "on",
		EnvBackgroundSummaryFlex: "off",
		EnvFlexFirstLanes:        "omi:auto:memories, omi:auto:conv-structure,",
		EnvFlexFirstTimeoutMs:    " 3000 ",
		EnvPTModel:               " gemini-3.8-flash ",
		EnvReservationStates:     `{"gemini-2.5-flash": "inactive", "gemini-3.8-flash": "auto"}`,
	}))
	if err != nil {
		t.Fatalf("ParseSwitches: %v", err)
	}
	if !switches.DreamOnDemand || switches.OutlineExplicitCache || switches.BackgroundFlexRetry || !switches.BackgroundOutlineFlex || switches.BackgroundSummaryFlex {
		t.Errorf("two-way switches = %+v", switches)
	}
	if !switches.FlexFirstOverride || len(switches.FlexFirstLanes) != 2 || !switches.FlexFirstLanes["omi:auto:memories"] {
		t.Errorf("flex-first lanes = %v (override %v)", switches.FlexFirstLanes, switches.FlexFirstOverride)
	}
	if switches.FlexFirstTimeoutMs != 3000 || switches.PTPin != "gemini-3.8-flash" {
		t.Errorf("timeout %d pin %q", switches.FlexFirstTimeoutMs, switches.PTPin)
	}
	if switches.PTOverrides["gemini-2.5-flash"] != rules.OverrideInactive || switches.PTOverrides["gemini-3.8-flash"] != rules.OverrideAuto {
		t.Errorf("overrides = %v", switches.PTOverrides)
	}
}

// Outline Flex graduated to default on; only an explicit off word rolls it back.
func TestParseSwitchesOutlineFlexDefaultsOn(t *testing.T) {
	config := loadCompiled(t).Config()
	switches, err := ParseSwitches(config, lookupFrom(map[string]string{}))
	if err != nil || !switches.BackgroundOutlineFlex || switches.BackgroundSummaryFlex {
		t.Errorf("defaults: %+v, %v; want outline Flex on and summary Flex off", switches, err)
	}
	for _, value := range []string{"off", "false", "0", "no", " OFF "} {
		switches, err := ParseSwitches(config, lookupFrom(map[string]string{EnvBackgroundOutlineFlex: value}))
		if err != nil || switches.BackgroundOutlineFlex {
			t.Errorf("%q: %+v, %v; want outline Flex off", value, switches, err)
		}
	}
}

func TestParseSwitchesFlexFirstLanesOff(t *testing.T) {
	config := loadCompiled(t).Config()
	for _, value := range []string{"", "off", "none", "false", "0", " OFF "} {
		switches, err := ParseSwitches(config, lookupFrom(map[string]string{EnvFlexFirstLanes: value}))
		if err != nil || !switches.FlexFirstOverride || len(switches.FlexFirstLanes) != 0 {
			t.Errorf("%q: %+v, %v; want an empty override", value, switches, err)
		}
	}
}

// Python ignores or misreads each of these values without saying so.
func TestParseSwitchesRefusesNonsense(t *testing.T) {
	config := loadCompiled(t).Config()
	cases := []struct {
		name, variable, value string
	}{
		{"a Dream switch word Python reads as off", EnvDreamOnDemand, "on"},
		{"an unknown word for the outline cache switch", EnvOutlineExplicitCache, "disabled"},
		{"an unknown word for the background Flex switch", EnvBackgroundFlexRetry, "maybe"},
		{"an unknown word for the outline Flex switch", EnvBackgroundOutlineFlex, "enabled"},
		{"an unknown word for the summary Flex switch", EnvBackgroundSummaryFlex, "enabled"},
		{"a flex-first lane that is not configured", EnvFlexFirstLanes, "omi:auto:conv-structure,omi:auto:typo"},
		{"a flex-first timeout that is not a number", EnvFlexFirstTimeoutMs, "10s"},
		{"a flex-first timeout of zero", EnvFlexFirstTimeoutMs, "0"},
		{"a negative flex-first timeout", EnvFlexFirstTimeoutMs, "-5"},
		{"a pin that names no reserved order", EnvPTModel, "gemini-3.1-flash-lite"},
		{"reservation states that are not JSON", EnvReservationStates, "gemini-2.5-flash=inactive"},
		{"reservation states that are not an object", EnvReservationStates, `["inactive"]`},
		{"a reservation state that is not a state", EnvReservationStates, `{"gemini-2.5-flash": "off"}`},
		{"a reservation state for a model with no order", EnvReservationStates, `{"gemini-9": "inactive"}`},
		{"duplicate reservation order", EnvReservationStates, `{"gemini-2.5-flash":"auto","gemini-2.5-flash":"inactive"}`},
		{"stray closing delimiter", EnvReservationStates, `{}]`},
		{"reservation states followed by more data", EnvReservationStates, `{} {}`},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			_, err := ParseSwitches(config, lookupFrom(map[string]string{tc.variable: tc.value}))
			if err == nil || !strings.Contains(err.Error(), tc.variable) {
				t.Errorf("ParseSwitches = %v, want an error naming %s", err, tc.variable)
			}
			if _, loadErr := Load(Compiled(), lookupFrom(map[string]string{tc.variable: tc.value})); loadErr == nil {
				t.Error("Load accepted the same switch")
			}
		})
	}
}
