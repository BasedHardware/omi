package integrationsstore_test

import (
	"context"
	"errors"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type fixtureViews struct{ readPlan bool }

func (v fixtureViews) Plan(_ context.Context, tx *docstore.Tx, uid string) (integrations.Plan, error) {
	if uid != owner {
		return integrations.Plan{}, errors.New("wrong owner")
	}
	if v.readPlan {
		ref, err := docstore.Doc("users", uid)
		if err != nil {
			return integrations.Plan{}, err
		}
		var row map[string]any
		if _, err := tx.Get(ref, &row); err != nil {
			return integrations.Plan{}, err
		}
		return integrations.Plan{ID: "operator", Paid: row["paid"] == true}, nil
	}
	return integrations.Plan{ID: "operator", Paid: true}, nil
}

func fixtureChannels(id string) integrationsstore.ChannelConfig {
	if id == "messaging_shared_reads" {
		enabled := integrations.ChannelPolicy{Enabled: true, AllOwners: true}
		return integrationsstore.ChannelConfig{KillSwitchPath: "config/messaging", Policies: map[string]integrations.ChannelPolicy{
			"telegram": enabled, "imessage": enabled, "whatsapp": enabled,
		}}
	}
	if !strings.HasPrefix(id, "messaging_seat") {
		return integrationsstore.ChannelConfig{}
	}
	return integrationsstore.ChannelConfig{KillSwitchPath: "config/messaging", Policies: map[string]integrations.ChannelPolicy{
		"imessage": {Enabled: true, AllOwners: true, Plans: new([]string{"operator", "architect"}), SeatCap: new(int64(1))},
	}}
}
