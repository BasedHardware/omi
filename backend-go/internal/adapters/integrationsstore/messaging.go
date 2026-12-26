package integrationsstore

import (
	"context"
	"net/http"
	"slices"
	"strings"
	"sync"

	integrationapi "github.com/BasedHardware/omi/backend-go/internal/api/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// Plans reads a valid subscription in the caller's read-only Firestore transaction.
type Plans interface {
	Plan(context.Context, *docstore.Tx, string) (integrations.Plan, error)
}

// ChannelConfig contains resolved cohort and channel policy plus an optional remote switch.
type ChannelConfig struct {
	Policies       map[string]integrations.ChannelPolicy
	KillSwitchPath string
	stage          string
}

type link struct {
	ID              string  `json:"id"`
	Channel         string  `json:"channel"`
	Provider        string  `json:"provider"`
	ExternalID      string  `json:"external_id"`
	Visible         bool    `json:"visible_in_app"`
	VoiceNotes      bool    `json:"voice_notes"`
	PrivateMemories bool    `json:"keep_private_memories_in_app"`
	Insights        bool    `json:"insights"`
	Handle          *string `json:"display_handle"`
	LinkedAt        string  `json:"linked_at"`
}

type linksResponse struct {
	Links        []link                               `json:"links"`
	Availability map[string]integrations.Availability `json:"availability"`
}

func (u unit) links(ctx context.Context, call apix.Call, _ struct{}) (linksResponse, error) {
	// A disabled channel never reads an entitlement. Keep refusing enabled
	// cohorts when their subscription reader is unavailable.
	if u.plans == nil && len(u.channels.Policies) != 0 {
		return linksResponse{}, responseError(http.StatusInternalServerError, integrationapi.PlansUnported, "Internal Server Error")
	}
	out := linksResponse{Availability: make(map[string]integrations.Availability, 3)}
	owner := call.Tenant()
	err := u.store.fenced(ctx, call, func(tx *docstore.Tx) error {
		// The same snapshot must cover the global switch and capacity documents.
		parent, err := docstore.Doc("users", owner)
		if err != nil {
			return err
		}
		rows, err := pages(docstore.GroupScan{
			Collection: "channel_links", Fields: []string{"channel", "provider", "external_id", "visible_in_app",
				"voice_notes", "keep_private_memories_in_app", "insights", "display_handle", "linked_at"},
		}, -1, func(page docstore.GroupScan) ([]docstore.ScanRow, error) {
			return tx.ScanChildren(parent, page)
		})
		if err != nil {
			return err
		}
		out.Links = make([]link, 0, len(rows))
		for _, row := range rows {
			view, valid := linkView(row)
			if !valid {
				return internalReadError()
			}
			out.Links = append(out.Links, view)
		}
		// Share the two common reads only within this transaction attempt.
		// Disabled channels should still need no subscription lookup.
		switches := sync.OnceValue(func() map[string]any { return u.channelSwitches(tx) })
		plan := sync.OnceValues(func() (integrations.Plan, error) { return u.plans.Plan(ctx, tx, owner) })
		membership := sync.OnceValues(func() (map[string]any, bool) { return u.membership(tx, owner) })
		for _, channel := range channelNames() {
			policy := u.channels.resolve(channel, membership)
			availability := u.channelAvailability(tx, owner, channel, policy, switches, plan)
			if availability.Reason != nil && *availability.Reason == "seat_cap" {
				waitlist, readErr := get(tx, "users", owner, "channel_waitlist", channel)
				availability.Waitlisted = readErr == nil && waitlist != nil
			}
			out.Availability[channel] = availability
		}
		return nil
	})
	return out, err
}

func linkView(row docstore.ScanRow) (link, bool) {
	fields := row.Fields
	channel, provider, external := text(fields["channel"]), text(fields["provider"]), text(fields["external_id"])
	stamp, ok := storedDate(fields["linked_at"])
	if !ok || channel == nil || provider == nil || external == nil {
		return link{}, false
	}
	view := link{ID: row.Path[strings.LastIndexByte(row.Path, '/')+1:], Channel: *channel, Provider: *provider,
		ExternalID: *external, LinkedAt: stamp, VoiceNotes: true, PrivateMemories: true, Handle: text(fields["display_handle"])}
	if fields["display_handle"] != nil && view.Handle == nil {
		return link{}, false
	}
	for key, dest := range map[string]*bool{"visible_in_app": &view.Visible, "voice_notes": &view.VoiceNotes,
		"keep_private_memories_in_app": &view.PrivateMemories, "insights": &view.Insights} {
		if raw, exists := fields[key]; exists {
			value, valid := storedBool(raw)
			if !valid {
				return link{}, false
			}
			*dest = value
		}
	}
	return view, true
}

func (u unit) channelAvailability(tx *docstore.Tx, owner, channel string, policy integrations.ChannelPolicy,
	switches func() map[string]any, readPlan func() (integrations.Plan, error)) integrations.Availability {
	if !policy.AllowsOwner(owner) || (u.channels.KillSwitchPath != "" && switches()[channel] != true) {
		return integrations.Availability{Reason: new("channel_disabled")}
	}
	plan, err := readPlan()
	switch {
	case err != nil:
		return integrations.Availability{Reason: new("unavailable")}
	case !plan.Paid:
		return integrations.Availability{Reason: new("paid_plan")}
	case policy.Plans != nil && !slices.Contains(*policy.Plans, plan.ID):
		return integrations.Availability{Reason: new("channel_plan")}
	case policy.SeatCap == nil:
		return integrations.Availability{Available: true}
	default:
		return seatState(tx, owner, channel, *policy.SeatCap)
	}
}

func (u unit) channelSwitches(tx *docstore.Tx) map[string]any {
	parts := strings.Split(u.channels.KillSwitchPath, "/")
	if len(parts) < 2 {
		return nil
	}
	row, err := get(tx, parts[0], parts[1], parts[2:]...)
	if err != nil {
		return nil
	}
	return row
}

func seatState(tx *docstore.Tx, owner, channel string, seatCap int64) integrations.Availability {
	member, err := get(tx, "channel_capacity", channel, "members", owner)
	if err != nil {
		return integrations.Availability{Reason: new("unavailable")}
	}
	if pyvalue.Truthy(member["link_ids"]) {
		return integrations.Availability{Available: true}
	}
	row, err := get(tx, "channel_capacity", channel)
	if err != nil || row["initialized"] != true {
		return integrations.Availability{Reason: new("unavailable")}
	}
	var count int64
	if v, exists := row["count"]; exists {
		n := integer(v)
		if n == nil {
			return integrations.Availability{Reason: new("unavailable")}
		}
		count = *n
	}
	if count < seatCap {
		return integrations.Availability{Available: true}
	}
	return integrations.Availability{Reason: new("seat_cap")}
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
