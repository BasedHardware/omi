package voiceproxystore

import (
	"context"
	"errors"
	"slices"
	"strings"
	"time"
	"unicode"

	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// LeadAgents resolves the button's current destination for the authenticated user.
type LeadAgents struct {
	Docs   *docstore.Store
	Clock  clock.Clock
	Getenv func(string) string
}

// LeadAgentState lists receivers even when Omi answers the button itself.
func (s LeadAgents) LeadAgentState(ctx context.Context, call apix.Call) (voiceproxy.LeadAgentResponse, error) {
	var state voiceproxy.LeadAgentResponse
	err := s.Docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		rows, err := receivers(tx)
		if err != nil {
			return err
		}
		state = voiceproxy.LeadAgentResponse{HostedAgents: []voiceproxy.HostedAgent{
			{ID: "agent:chatgpt", Agent: "chatgpt", Name: "ChatGPT"},
			{ID: "agent:claude", Agent: "claude", Name: "Claude"},
		}}
		for i := range state.HostedAgents {
			if showErr := s.showReceiver(ctx, &state.HostedAgents[i], rows); showErr != nil {
				return showErr
			}
		}
		switch strings.ToLower(strip(s.Getenv("BUTTON_TO_AGENT_ENABLED"))) {
		case "0", "false", "off", "no":
			return nil
		}
		return selectAgent(tx, &state)
	})
	if err != nil {
		return voiceproxy.LeadAgentResponse{}, voiceFailure(err)
	}
	return state, nil
}

type receiver struct {
	created time.Time
	fields  map[string]any
}

var errReceiver = errors.New("invalid button receiver")

func receivers(tx docstore.TenantReadTx) ([]receiver, error) {
	var rows []receiver
	q := docstore.Stream{Collection: "button_agents", Fields: []string{
		"created_at", "ended_at", "agent", "expires_at", "grant_id", "last_delivered_at", "last_delivery_error",
	}}
	err := tx.StreamChildren(q, func(row docstore.ScanRow) (bool, error) {
		created, ok := row.Fields["created_at"].(time.Time)
		if !ok {
			return false, errReceiver
		}
		if !pyvalue.Truthy(row.Fields["ended_at"]) {
			if _, present := row.Fields["agent"]; !present {
				return false, errReceiver
			}
			rows = append(rows, receiver{created, row.Fields})
		}
		return false, nil
	})
	// Keep Firestore's document order on ties, as Python's stable sort does.
	slices.SortStableFunc(rows, func(a, b receiver) int { return b.created.Compare(a.created) })
	return rows, err
}

func (s LeadAgents) showReceiver(ctx context.Context, agent *voiceproxy.HostedAgent, rows []receiver) error {
	var shown map[string]any
	for _, row := range rows {
		if row.fields["agent"] != agent.Agent {
			continue
		}
		if shown == nil {
			shown = row.fields
		}
		live, err := s.live(ctx, row.fields)
		if err != nil {
			return err
		}
		if live {
			shown, agent.Ready = row.fields, true
			break
		}
	}
	if v := shown["last_delivery_error"]; v != nil {
		message, ok := v.(string)
		if !ok {
			return errReceiver
		}
		agent.LastDeliveryError = &message
	}
	if v := shown["last_delivered_at"]; v != nil {
		at, ok := v.(time.Time)
		if !ok {
			return errReceiver
		}
		format := "2006-01-02T15:04:05Z"
		if at.Nanosecond() != 0 {
			format = "2006-01-02T15:04:05.000000Z"
		}
		stamp := at.UTC().Format(format)
		agent.LastDeliveredAt = &stamp
	}
	return nil
}

func (s LeadAgents) live(ctx context.Context, fields map[string]any) (bool, error) {
	if fields["agent"] == "claude" {
		return true, nil
	}
	expires, ok := fields["expires_at"].(time.Time)
	if !ok {
		return false, errReceiver
	}
	if !expires.After(s.Clock.Now()) {
		return false, nil
	}
	id, ok := fields["grant_id"].(string)
	if !ok {
		return false, errReceiver
	}
	if strip(id) == "" {
		return false, nil
	}
	grants, err := s.Docs.LookupMCPCredential(ctx, "mcp_oauth_grants", "__name__", id)
	if err != nil || len(grants) == 0 {
		return false, err
	}
	return !pyvalue.Truthy(grants[0]["revoked_at"]) && grants[0]["status"] != "revoked", nil
}

func selectAgent(tx docstore.TenantReadTx, state *voiceproxy.LeadAgentResponse) error {
	var profile struct {
		ID any `firestore:"lead_agent_key_id"`
	}
	if _, err := tx.Get(nil, &profile); err != nil {
		return err
	}
	key, ok := profile.ID.(string)
	if !ok || key == "" {
		return nil
	}
	for _, agent := range state.HostedAgents {
		if agent.ID == key {
			if agent.Ready {
				state.KeyID = &key
			}
			return nil
		}
	}
	rows, err := tx.CredentialMetadata(true, key, "")
	if err != nil || len(rows) == 0 {
		return err
	}
	name, named := rows[0].Fields["name"].(string)
	base, app := strings.CutSuffix(strip(name), " (Omi app)")
	if named && app && strings.ToLower(strip(base)) == "instinct" {
		return nil
	}
	state.KeyID = &key
	return nil
}

func strip(text string) string {
	// Python str.strip also consumes the four ASCII information separators.
	return strings.TrimFunc(text, func(r rune) bool { return unicode.IsSpace(r) || (r >= 0x1c && r <= 0x1f) })
}
