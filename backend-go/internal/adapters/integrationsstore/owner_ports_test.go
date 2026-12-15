package integrationsstore_test

import (
	"context"
	"encoding/json"
	"errors"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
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

func (fixtureViews) Memories(_ context.Context, call apix.Call, q integrations.Page) ([]integrations.Memory, error) {
	if call.Tenant() != owner || q.Limit != 2 || q.Offset != 1 {
		return nil, errors.New("wrong memory scope or page")
	}
	return []integrations.Memory{{Locked: true, Fields: map[string]json.RawMessage{
		"id": json.RawMessage(`"m1"`), "uid": json.RawMessage(`"uid-test-integrations"`),
		"content": json.RawMessage(`"` + strings.Repeat("x", 75) + `"`), "is_locked": json.RawMessage(`true`),
		"app_id": json.RawMessage(`null`),
	}},
		{Fields: map[string]json.RawMessage{"id": json.RawMessage(`"malformed"`)}},
		{Locked: true, Fields: map[string]json.RawMessage{"content": json.RawMessage(`null`)}},
	}, nil
}

func (fixtureViews) Conversations(_ context.Context, call apix.Call, q integrations.ConversationQuery) ([]integrations.Conversation, error) {
	if call.Tenant() != owner || !q.IncludeDiscarded || q.Start == nil || len(q.Statuses) != 1 ||
		q.Statuses[0] != "completed" || q.Start.Format("2006-01-02") != "2026-12-01" {
		return nil, errors.New("wrong conversation scope or filters")
	}
	return []integrations.Conversation{fixtureConversation()}, nil
}

func (fixtureViews) Search(_ context.Context, call apix.Call, q integrations.SearchQuery) (integrations.SearchResult, error) {
	if call.Tenant() != owner || !q.IncludeDiscarded || q.Query != "fixture" || q.Page != 2 || q.PerPage != 1 ||
		q.End == nil || *q.End != 1796169599 {
		return integrations.SearchResult{}, errors.New("wrong search scope, page or filters")
	}
	c := fixtureConversation()
	c.Discarded = new(true)
	return integrations.SearchResult{Conversations: []integrations.Conversation{c}, TotalPages: 3, CurrentPage: 2, PerPage: 1}, nil
}

func (fixtureViews) Tasks(_ context.Context, call apix.Call, q integrations.TaskQuery) ([]integrations.Task, error) {
	if call.Tenant() != owner || q.Completed == nil || *q.Completed || q.Due.End == nil ||
		q.Due.End.Format("15:04:05.999999") != "23:59:59.999999" || q.ConversationID == nil || *q.ConversationID != "c1" {
		return nil, errors.New("wrong task scope or filters")
	}
	return []integrations.Task{{ID: "task1", Description: strings.Repeat("界", 71), Locked: true, ConversationID: new("c1")}}, nil
}

func fixtureConversation() integrations.Conversation {
	return integrations.Conversation{ID: "c1", CreatedAt: "2026-12-01T00:00:00Z", Source: "omi", Discarded: new(false),
		Segments: new([]integrations.Segment{{Text: "one"}, {Text: "two"}})}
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
