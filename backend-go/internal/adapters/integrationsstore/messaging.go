package integrationsstore

import (
	"context"
	"net/http"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Plans reads a valid subscription in the caller's read-only Firestore transaction.
type Plans interface {
	Plan(context.Context, *docstore.Tx, string) (integrations.Plan, error)
}

// ChannelConfig contains resolved cohort and channel policy plus an optional remote switch.
type ChannelConfig struct {
	Policies       map[string]integrations.ChannelPolicy
	KillSwitchPath string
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
	if u.plans == nil {
		return linksResponse{}, responseError(http.StatusInternalServerError, plansUnported, "Internal Server Error")
	}
	out := linksResponse{Availability: make(map[string]integrations.Availability, 3)}
	owner := call.Tenant()
	err := u.store.fenced(ctx, call, func(tx *docstore.Tx) error {
		rows, err := scanChildren(tx, owner, docstore.GroupScan{
			Collection: "channel_links", Fields: []string{"channel", "provider", "external_id", "visible_in_app",
				"voice_notes", "keep_private_memories_in_app", "insights", "display_handle", "linked_at"},
		}, -1)
		if err != nil {
			return err
		}
		out.Links = make([]link, 0, len(rows))
		for _, row := range rows {
			view, valid := linkView(row)
			if !valid {
				return responseError(http.StatusInternalServerError, readFailed, "Internal Server Error")
			}
			out.Links = append(out.Links, view)
		}
		for _, channel := range []string{"telegram", "imessage", "whatsapp"} {
			out.Availability[channel] = u.channelAvailability(ctx, tx, owner, channel)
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

func (u unit) channelAvailability(ctx context.Context, tx *docstore.Tx, owner, channel string) integrations.Availability {
	policy := u.channels.Policies[channel]
	if !policy.AllowsOwner(owner) || !u.channelRemotelyEnabled(tx, channel) {
		return integrations.Availability{Reason: new("channel_disabled")}
	}
	plan, err := u.plans.Plan(ctx, tx, owner)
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

func (u unit) channelRemotelyEnabled(tx *docstore.Tx, channel string) bool {
	if u.channels.KillSwitchPath == "" {
		return true
	}
	parts := strings.Split(u.channels.KillSwitchPath, "/")
	if len(parts) < 2 {
		return false
	}
	row, err := get(tx, parts[0], parts[1], parts[2:]...)
	return err == nil && row[channel] == true
}

func seatState(tx *docstore.Tx, owner, channel string, seatCap int64) integrations.Availability {
	member, err := get(tx, "channel_capacity", channel, "members", owner)
	if err != nil {
		return integrations.Availability{Reason: new("unavailable")}
	}
	if truth(member["link_ids"]) {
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
	waitlist, err := get(tx, "users", owner, "channel_waitlist", channel)
	return integrations.Availability{Reason: new("seat_cap"), Waitlisted: err == nil && waitlist != nil}
}
