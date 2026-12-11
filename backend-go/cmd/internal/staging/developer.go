// Package staging composes local draft units from their independent owner adapters.
package staging

import (
	"context"
	"errors"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/apiratelimit"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/devapistore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/folderstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/goalstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Developer composes the implemented read projections for a local draft.
// Memory listing and the daily cap remain gated until their owner ports land.
func Developer(docs *docstore.Store, redis *redisx.Client, clk clock.Clock, secret, cursor string) (apix.Unit, error) {
	owned := devapistore.New(docs, []byte(cursor))
	peers := stagedReads{
		conversations: conversationviews.New(docs, crypt.New(secret)),
		folders:       folderstore.New(docs, folderstore.UUID4),
		goals:         goalstore.New(docs, clk, nil, nil),
		actions:       actionitemstore.New(docs, redis, nil, clk, actionitemstore.Config{}),
	}
	allow := func(context.Context, apix.Call, apix.Input) (map[string]string, *apix.Error) { return nil, nil }
	var limits developer.RateBucket = func(context.Context, apix.Call, apix.RateLimit, string) (apix.Count, error) {
		return apix.Count{}, errors.New("developer staging Redis unavailable")
	}
	if redis != nil {
		limiter, err := apiratelimit.New(redis, apiratelimit.Config{Boost: 1})
		if err != nil {
			return apix.Unit{}, err
		}
		limits = func(ctx context.Context, _ apix.Call, limit apix.RateLimit, key string) (apix.Count, error) {
			return limiter.Take(ctx, limit, key)
		}
	}
	return developer.Unit(developer.Ports{
		Keys: owned, Content: owned, Conversations: peers, Memories: peers, ActionItems: peers,
		Folders: peers, Goals: peers, Fences: developer.Fences{Cutover: allow, Directory: allow, DailyCap: allow},
		Limits: limits,
	})
}

type stagedReads struct {
	conversations *conversationviews.Store
	folders       *folderstore.Store
	goals         *goalstore.Store
	actions       *actionitemstore.Store
}

func (s stagedReads) ConversationPage(ctx context.Context, call apix.Call, q developer.PageQuery) (developer.Page, error) {
	page, err := s.conversations.List(ctx, call, conversations.Filter{
		Limit: q.Limit, Offset: q.Offset, Folder: q.FolderID, Start: q.Start, End: q.End, Starred: q.Starred,
	})
	rows := make([]developer.Document, 0, len(page.Rows))
	for _, row := range page.Rows {
		rows = append(rows, stagedConversation(row, q.IncludeText))
	}
	return developer.Page{Rows: rows}, err
}

func (s stagedReads) Conversation(ctx context.Context, call apix.Call, id string, includeText bool) (developer.Document, error) {
	row, err := s.conversations.ReadDetail(ctx, call, id, false)
	return stagedConversation(row, includeText), err
}

func stagedConversation(row conversations.Detail, includeText bool) developer.Document {
	if row.ID == "" {
		return nil
	}
	result := developer.Document{
		"id": row.ID, "created_at": row.CreatedAt, "started_at": row.StartedAt, "finished_at": row.FinishedAt,
		"source": row.Source, "status": row.Status, "language": row.Language, "folder_id": row.FolderID,
		"discarded": row.Discarded, "starred": row.Starred, "is_locked": row.Locked,
		"structured": developer.Document{"title": row.Title, "overview": row.Overview, "emoji": row.Emoji, "category": row.Category},
	}
	if includeText && !row.Locked {
		result["transcript_segments"] = row.Segments
	}
	return result
}

func (s stagedReads) MemoryPage(context.Context, apix.Call, developer.PageQuery) (developer.Page, error) {
	return developer.Page{}, &apix.Error{Status: 503, Reason: developer.ReasonUnavailable, Detail: "Memory projection unavailable"}
}

func (s stagedReads) ActionItemPage(ctx context.Context, call apix.Call, q developer.PageQuery) (developer.Page, error) {
	page, err := s.actions.List(ctx, call, actionitemstore.ListQuery{
		Limit: q.Limit, Offset: q.Offset, Start: q.Start, End: q.End,
		ConversationID: q.Conversation, Completed: q.Completed, Budget: actionitemstore.Budget{MaxDocuments: 5000},
	})
	rows := make([]developer.Document, 0, len(page.Rows))
	for _, row := range page.Rows {
		fields := developer.Document(row.Fields)
		fields["id"] = row.ID
		rows = append(rows, fields)
	}
	return developer.Page{Rows: rows, Headers: map[string]string{"X-Reads": strconv.Itoa(page.Documents)}}, err
}

func (s stagedReads) Folders(ctx context.Context, call apix.Call) ([]developer.Document, error) {
	page, err := s.folders.List(ctx, call)
	rows := make([]developer.Document, 0, len(page.Folders))
	for _, row := range page.Folders {
		rows = append(rows, developer.Document{"id": row.ID, "name": row.Name, "description": row.Description})
	}
	return rows, err
}

func (s stagedReads) Goals(ctx context.Context, call apix.Call, limit int, inactive bool) ([]developer.Document, error) {
	result, err := s.goals.Read(ctx, call, goals.Read{Operation: goals.List, IncludeEnded: inactive})
	rows, parseErr := goalRows(result, err)
	return rows[:min(limit, len(rows))], parseErr
}

func (s stagedReads) Goal(ctx context.Context, call apix.Call, id string) (developer.Document, error) {
	result, err := s.goals.Read(ctx, call, goals.Read{Operation: goals.Get, ID: id})
	if err != nil {
		return nil, err
	}
	row, ok := result.(goals.Document)
	if !ok {
		return nil, errors.New("invalid goal projection")
	}
	return row, nil
}

func (s stagedReads) GoalHistory(ctx context.Context, call apix.Call, id string, days int) ([]developer.Document, error) {
	result, err := s.goals.Read(ctx, call, goals.Read{Operation: goals.History, ID: id, Limit: days})
	return goalRows(result, err)
}

func goalRows(value any, err error) ([]goals.Document, error) {
	if err != nil {
		return nil, err
	}
	rows, ok := value.([]goals.Document)
	if !ok {
		return nil, errors.New("invalid goal list projection")
	}
	return rows, nil
}
