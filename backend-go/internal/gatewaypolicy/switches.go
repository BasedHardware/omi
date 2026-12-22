package gatewaypolicy

import (
	"encoding/json"
	"encoding/json/jsontext"
	"fmt"
	"slices"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/gatewaypolicy/rules"
)

// The operator switches, by the names the Python gateway reads.
const (
	EnvDreamOnDemand         = "DREAM_ON_DEMAND_ENABLED"
	EnvOutlineExplicitCache  = "LLM_GATEWAY_OUTLINE_EXPLICIT_CACHE"
	EnvFlexFirstLanes        = "LLM_GATEWAY_FLEX_FIRST_LANES"
	EnvFlexFirstTimeoutMs    = "LLM_GATEWAY_FLEX_FIRST_TIMEOUT_MS"
	EnvBackgroundFlexRetry   = "LLM_GATEWAY_BACKGROUND_FLEX_RETRY"
	EnvBackgroundOutlineFlex = "LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX"
	EnvBackgroundSummaryFlex = "LLM_GATEWAY_BACKGROUND_SUMMARY_FLEX"
	EnvPTModel               = "OMI_VERTEX_PT_MODEL"
	EnvReservationStates     = "OMI_VERTEX_RESERVATION_STATES"
)

// word is a switch value as Python compares it: trimmed and lower-cased.
func word(raw string) string {
	return strings.ToLower(strings.TrimSpace(raw))
}

// onOff reads a two-way switch. on and off are the words Python gives each meaning; any
// other word is refused, because Python would silently read it as one of the two.
func onOff(lookup Lookup, name string, fallback bool, on, off []string) (bool, error) {
	raw, set := lookup(name)
	if !set {
		return fallback, nil
	}
	switch value := word(raw); {
	case slices.Contains(on, value):
		return true, nil
	case slices.Contains(off, value):
		return false, nil
	}
	return false, fmt.Errorf("%s: %q is not one of %v or %v", name, raw, on, off)
}

func flexFirstLanes(config rules.Config, lookup Lookup) (lanes map[string]bool, override bool, err error) {
	raw, set := lookup(EnvFlexFirstLanes)
	if !set {
		return nil, false, nil
	}
	lanes = map[string]bool{}
	if slices.Contains([]string{"", "off", "none", "false", "0"}, word(raw)) {
		return lanes, true, nil
	}
	for part := range strings.SplitSeq(raw, ",") {
		lane := strings.TrimSpace(part)
		if lane == "" {
			continue
		}
		if _, known := config.Lanes[lane]; !known {
			return nil, false, fmt.Errorf("%s: unknown lane %q", EnvFlexFirstLanes, lane)
		}
		lanes[lane] = true
	}
	return lanes, true, nil
}

func flexFirstTimeout(lookup Lookup) (int, error) {
	raw, _ := lookup(EnvFlexFirstTimeoutMs)
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return 0, nil
	}
	value, err := strconv.Atoi(raw)
	if err != nil || value <= 0 {
		return 0, fmt.Errorf("%s: %q is not a positive whole number of milliseconds", EnvFlexFirstTimeoutMs, raw)
	}
	return value, nil
}

func ptPin(config rules.Config, lookup Lookup) (string, error) {
	raw, _ := lookup(EnvPTModel)
	pin := strings.TrimSpace(raw)
	if pin != "" && !slices.Contains(config.PT.ReservationModels, pin) {
		return "", fmt.Errorf("%s: %q does not name a reserved order %v", EnvPTModel, pin, config.PT.ReservationModels)
	}
	return pin, nil
}

func ptOverrides(config rules.Config, lookup Lookup) (map[string]rules.StateOverride, error) {
	raw, _ := lookup(EnvReservationStates)
	if strings.TrimSpace(raw) == "" {
		return map[string]rules.StateOverride{}, nil
	}
	var wire map[string]string
	if !jsontext.Value(raw).IsValid() || json.Unmarshal([]byte(raw), &wire) != nil || wire == nil {
		return nil, fmt.Errorf("%s: not a JSON object of model to state", EnvReservationStates)
	}
	overrides := make(map[string]rules.StateOverride, len(wire))
	for model, name := range wire {
		override, known := rules.ParseStateOverride(name)
		if !known || !slices.Contains(config.PT.ReservationModels, model) {
			return nil, fmt.Errorf("%s: %q: %q is not a reserved order with a known state", EnvReservationStates, model, name)
		}
		overrides[model] = override
	}
	return overrides, nil
}

// ParseSwitches reads every operator switch once. A value Python would silently ignore or
// misread is an error here, so a typing mistake stops the roll-out instead of changing
// behaviour quietly.
func ParseSwitches(config rules.Config, lookup Lookup) (rules.Switches, error) {
	var (
		sw  rules.Switches
		err error
	)
	yes, no := []string{"1", "true", "yes"}, []string{"", "0", "false", "no", "off"}
	if sw.DreamOnDemand, err = onOff(lookup, EnvDreamOnDemand, false, yes, no); err != nil {
		return rules.Switches{}, err
	}
	enabled, disabled := []string{"", "on", "true", "1", "yes"}, []string{"off", "false", "0", "no"}
	if sw.OutlineExplicitCache, err = onOff(lookup, EnvOutlineExplicitCache, true, enabled, disabled); err != nil {
		return rules.Switches{}, err
	}
	if sw.BackgroundFlexRetry, err = onOff(lookup, EnvBackgroundFlexRetry, true, enabled, disabled); err != nil {
		return rules.Switches{}, err
	}
	if sw.BackgroundOutlineFlex, err = onOff(lookup, EnvBackgroundOutlineFlex, true, enabled, disabled); err != nil {
		return rules.Switches{}, err
	}
	on, off := []string{"on", "true", "1", "yes"}, []string{"", "off", "false", "0", "no"}
	if sw.BackgroundSummaryFlex, err = onOff(lookup, EnvBackgroundSummaryFlex, false, on, off); err != nil {
		return rules.Switches{}, err
	}
	if sw.FlexFirstLanes, sw.FlexFirstOverride, err = flexFirstLanes(config, lookup); err != nil {
		return rules.Switches{}, err
	}
	if sw.FlexFirstTimeoutMs, err = flexFirstTimeout(lookup); err != nil {
		return rules.Switches{}, err
	}
	if sw.PTPin, err = ptPin(config, lookup); err != nil {
		return rules.Switches{}, err
	}
	if sw.PTOverrides, err = ptOverrides(config, lookup); err != nil {
		return rules.Switches{}, err
	}
	return sw, nil
}
