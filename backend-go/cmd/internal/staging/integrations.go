package staging

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	"github.com/BasedHardware/omi/backend-go/internal/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// IntegrationPorts binds the local store projections without enabling messaging rollout.
func IntegrationPorts(docs *docstore.Store, redis *redisx.Client, clk clock.Clock, secret string) (integrationsstore.Plans, integrationsstore.Views) {
	readers := stagingReaders{
		conversations: conversationviews.New(docs, crypt.New(secret)),
		tasks:         actionitemstore.New(docs, redis, nil, clk, actionitemstore.Config{}),
	}
	return stagingPlans{clock: clk}, integrationsstore.Views{Conversations: readers, Tasks: readers}
}

type stagingPlans struct{ clock clock.Clock }

func (p stagingPlans) Plan(_ context.Context, tx *docstore.Tx, owner string) (integrations.Plan, error) {
	root, err := docstore.Doc("users", owner)
	if err != nil {
		return integrations.Plan{}, err
	}
	var user map[string]any
	if _, readErr := tx.Get(root, &user); readErr != nil {
		return integrations.Plan{}, readErr
	}
	subscription, err := rules.ParseSubscription(user, false)
	if err != nil {
		return integrations.Plan{}, err
	}
	id, err := subscription.ValidPlan(p.clock.Now(), nil)
	return integrations.Plan{ID: id, Paid: rules.PhoneProfile(id) == "paid"}, err
}

type stagingReaders struct {
	conversations *conversationviews.Store
	tasks         *actionitemstore.Store
}

func (s stagingReaders) Conversations(ctx context.Context, call apix.Call, q integrations.ConversationQuery) ([]integrations.Conversation, error) {
	page, err := s.conversations.List(ctx, call, conversations.Filter{
		Limit: q.Limit, Offset: q.Offset, IncludeDiscarded: q.IncludeDiscarded, Statuses: q.Statuses, Start: q.Start, End: q.End,
	})
	rows := make([]integrations.Conversation, 0, len(page.Rows))
	for _, row := range page.Rows {
		if row.Locked {
			continue
		}
		rows = append(rows, integrations.Conversation{
			ID: row.ID, CreatedAt: row.CreatedAt.Format(time.RFC3339Nano), StartedAt: stageDate(row.StartedAt),
			FinishedAt: stageDate(row.FinishedAt), Source: row.Source, Language: row.Language, Status: new(row.Status),
			Discarded:  new(row.Discarded),
			Structured: &integrations.Summary{Title: row.Title, Overview: row.Overview, ActionItems: []integrations.SummaryAction{}, Events: []integrations.SummaryEvent{}},
		})
	}
	return rows, err
}

func (s stagingReaders) Search(context.Context, apix.Call, integrations.SearchQuery) (integrations.SearchResult, error) {
	return integrations.SearchResult{}, errors.New("integration search projection unavailable")
}

func (s stagingReaders) Tasks(ctx context.Context, call apix.Call, q integrations.TaskQuery) ([]integrations.Task, error) {
	page, err := s.tasks.List(ctx, call, actionitemstore.ListQuery{
		Limit: q.Limit, Offset: q.Offset, Start: q.Start, End: q.End, DueStart: q.Due.Start, DueEnd: q.Due.End,
		Completed: q.Completed, ConversationID: q.ConversationID, Budget: actionitemstore.Budget{MaxDocuments: 5000},
	})
	rows := make([]integrations.Task, 0, len(page.Rows))
	for _, row := range page.Rows {
		description, ok := row.Fields["description"].(string)
		if !ok {
			continue
		}
		rows = append(rows, integrations.Task{ID: row.ID, Description: description,
			Completed: row.Fields["completed"] == true, Locked: row.Fields["is_locked"] == true,
			CreatedAt: stageText(row.Fields["created_at"]), UpdatedAt: stageText(row.Fields["updated_at"]),
			DueAt: stageText(row.Fields["due_at"]), CompletedAt: stageText(row.Fields["completed_at"]),
			ConversationID: stageText(row.Fields["conversation_id"]),
		})
	}
	return rows, err
}

func stageDate(value *time.Time) *string {
	if value == nil {
		return nil
	}
	return new(value.Format(time.RFC3339Nano))
}

func stageText(value any) *string {
	switch value := value.(type) {
	case string:
		return &value
	case time.Time:
		return new(value.Format(time.RFC3339Nano))
	default:
		return nil
	}
}
