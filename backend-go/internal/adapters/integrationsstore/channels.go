package integrationsstore

import (
	"context"
	"encoding/json"
	"strings"
	"sync"

	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	"github.com/BasedHardware/omi/backend-go/internal/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func channelNames() [3]string { return [3]string{"telegram", "imessage", "whatsapp"} }

func channelConfig(clk clock.Clock, lookup func(string) (string, bool)) (channelPlans, ChannelConfig) {
	raw, configured := lookup("OMI_MESSAGING_CHANNEL_POLICY")
	path, _ := lookup("OMI_MESSAGING_KILL_SWITCH_DOC")
	stage, ok := lookup("OMI_ENV_STAGE")
	if !ok {
		stage = "local"
	}
	cfg := ChannelConfig{Policies: make(map[string]integrations.ChannelPolicy), KillSwitchPath: path, stage: strings.ToLower(strings.TrimSpace(stage))}
	if configured {
		var rows map[string]json.RawMessage
		if json.Unmarshal([]byte(raw), &rows) == nil {
			for name := range rows {
				cfg.Policies[name] = channelPolicy(name, rows[name])
			}
		}
	} else if enabled, _ := lookup("OMI_MESSAGING_CHANNELS"); strings.EqualFold(enabled, "on") {
		members, _ := lookup("OMI_MESSAGING_CHANNELS_UIDS")
		owners := strings.Split(members, ",")
		for i := range owners {
			owners[i] = strings.TrimSpace(owners[i])
		}
		for _, name := range channelNames() {
			cfg.Policies[name] = integrations.ChannelPolicy{Enabled: true, Owners: owners}
		}
	}
	return channelPlans{clk}, cfg
}

func channelPolicy(name string, raw json.RawMessage) integrations.ChannelPolicy {
	var row map[string]json.RawMessage
	var off integrations.ChannelPolicy
	// Disabled channels can still have occupied seats to release on unlink.
	var enabled *bool
	if json.Unmarshal(raw, &row) != nil || json.Unmarshal(row["enabled"], &enabled) != nil || enabled == nil {
		return off
	}
	p := integrations.ChannelPolicy{Enabled: *enabled}
	cohort, exists := row["cohort"]
	p.AllOwners = string(cohort) == `"*"`
	if exists && !p.AllOwners && !stringList(cohort, &p.Owners) {
		return off
	}
	capValue, hasCap := row["seat_cap"]
	unlimited := string(capValue) == `"off"`
	if !unlimited && name == "imessage" {
		p.SeatCap = new(int64(180))
		p.Plans = new([]string{"operator", "architect"})
	}
	if hasCap && !unlimited {
		if json.Unmarshal(capValue, &p.SeatCap) != nil || (p.SeatCap == nil && name == "imessage") || (p.SeatCap != nil && *p.SeatCap < 0) {
			return off
		}
	}
	if plans, exists := row["plans"]; exists && (name == "imessage" || string(plans) != "null") {
		p.Plans = new([]string)
		if !stringList(plans, p.Plans) {
			return off
		}
	}
	return p
}

func stringList(raw json.RawMessage, dst *[]string) bool {
	var values []*string
	if json.Unmarshal(raw, &values) != nil || values == nil {
		return false
	}
	*dst = make([]string, len(values))
	for i, v := range values {
		if v == nil {
			return false
		}
		(*dst)[i] = *v
	}
	return true
}

type channelPlans struct {
	clock clock.Clock
}

func (p channelPlans) Plan(_ context.Context, tx *docstore.Tx, owner string) (integrations.Plan, error) {
	user, err := get(tx, "users", owner)
	if err != nil {
		return integrations.Plan{}, err
	}
	now := p.clock.Now()
	// The stored "pro" alias still counts: Python keeps it until the alias retirement ships.
	sub, err := rules.EffectiveSubscription(user, now, false)
	if err != nil {
		return integrations.Plan{}, err
	}
	id, err := sub.ValidPlan(now, nil)
	return integrations.Plan{ID: id, Paid: id != "" && id != rules.Basic}, err
}

func (u unit) membership(tx *docstore.Tx, owner string) (map[string]any, bool) {
	return u.channels.membership(owner, func() (map[string]any, error) {
		return get(tx, "rollout_cohorts", owner)
	})
}

// SessionCohort applies config.messaging.cohort_enabled(uid) in the listing snapshot.
// Link visibility is independent of the plan and seat checks used for new links.
func SessionCohort(lookup func(string) (string, bool)) func(docstore.TenantReadTx, string) bool {
	_, cfg := channelConfig(clock.System{}, lookup)
	return func(tx docstore.TenantReadTx, owner string) bool {
		membership := sync.OnceValues(func() (map[string]any, bool) {
			return cfg.membership(owner, func() (map[string]any, error) {
				var row map[string]any
				_, err := tx.RolloutCohorts(&row)
				return row, err
			})
		})
		for _, name := range channelNames() {
			if cfg.resolve(name, membership).AllowsOwner(owner) {
				return true
			}
		}
		return false
	}
}

func (cfg ChannelConfig) membership(owner string, read func() (map[string]any, error)) (map[string]any, bool) {
	switch cfg.stage {
	case "local", "offline", "dev", "prod":
	default:
		return nil, false
	}
	if len(owner) > 256 || strings.HasPrefix(owner, "_ramp") || strings.TrimSpace(owner) != owner {
		return nil, false
	}
	row, err := read()
	if err != nil || row == nil {
		return nil, err == nil
	}
	cohorts, ok := row["cohorts"].(map[string]any)
	if !ok {
		return nil, false
	}
	for _, raw := range cohorts {
		flags, valid := raw.(map[string]any)
		if !valid {
			return nil, false
		}
		for _, v := range flags {
			if _, isFlag := v.(bool); !isFlag {
				return nil, false
			}
		}
	}
	flags, ok := cohorts[cfg.stage].(map[string]any)
	if !ok {
		return nil, true
	}
	return flags, true
}

func (cfg ChannelConfig) resolve(channel string, membership func() (map[string]any, bool)) integrations.ChannelPolicy {
	p := cfg.Policies[channel]
	if !p.Enabled || p.AllOwners {
		return p
	}
	// config.rollout_cohorts only registers telegram and imessage.
	if channel != "imessage" && channel != "telegram" {
		return integrations.ChannelPolicy{}
	}
	flags, ok := membership()
	if !ok {
		return integrations.ChannelPolicy{}
	}
	if enabled, exists := flags["messaging-"+channel]; exists {
		p.Enabled = enabled == true
		p.AllOwners = true
	}
	return p
}
