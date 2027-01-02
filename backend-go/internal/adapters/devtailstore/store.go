// Package devtailstore persists developer requests using owner-fenced transactions.
package devtailstore

import (
	"context"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

type doc = devtail.Document

// GCS removes prompt embeddings, screen frames and linked evidence.
type GCS interface {
	DeleteEvidence(ctx context.Context, call apix.Call, operation, conversationID string) error
}

// Hit carries identity and rank only. Firestore supplies all returned content.
type Hit struct {
	ID    string
	Score float64
}

// Results reports which search backends answered.
type Results struct {
	Hits             []Hit
	Vectors, Keyword bool
}

// SearchIndex combines vector and optional keyword hits and owns vector cleanup.
type SearchIndex interface {
	Search(context.Context, apix.Call, string, devtail.Search) (Results, error)
	DeleteConversation(ctx context.Context, call apix.Call, operation, id string) error
	DeleteTranscriptChunks(ctx context.Context, call apix.Call, operation, id string) error
}

// Reminder is the post-commit action item state.
type Reminder struct {
	ID, Description, Status string
	Completed, Deleted      bool
	Due                     *time.Time
}

// FCM schedules or cancels reminders.
type FCM interface {
	Sync(context.Context, apix.Call, string, Reminder) error
}

// MemoryHooks isolates category inference and post-commit capture/persona work.
type MemoryHooks interface {
	Category(context.Context, apix.Call, string, string) (string, error)
	Capture(ctx context.Context, c apix.Call, operation string, ids []string, refreshPublic bool) error
}

// Store receives all dependencies from its caller.
type Store struct {
	Docs          *docstore.Store
	Redis         *redisx.Client
	Clock         clock.Clock
	Objects       GCS
	Index         SearchIndex
	Notifications FCM
	Memories      MemoryHooks
}

func text(v any) string {
	if s, ok := v.(string); ok {
		return s
	}
	return ""
}
func project(d doc, fields string) doc {
	out := doc{}
	for k := range strings.FieldsSeq(fields) {
		out[k] = d[k]
	}
	return out
}

// Change dispatches a validated write.
func (s *Store) Change(ctx context.Context, c apix.Call, w devtail.Change) (devtail.Document, error) {
	if err := c.Err(); err != nil {
		return nil, err
	}
	switch w.Resource {
	case "keys":
		if w.Method == remove {
			return s.revoke(ctx, c, w.ID, w.MCP)
		}
		return s.issue(ctx, c, w.Rows[0], w.MCP)
	case "goals":
		return s.goal(ctx, c, w)
	case "conversations":
		return s.conversation(ctx, c, w)
	case "action_items", "memories":
		if w.Method == create {
			return s.createRows(ctx, c, w)
		}
		return s.edit(ctx, c, w)
	default:
		return nil, docstore.ErrPath
	}
}

const (
	create = "POST"
	remove = "DELETE"
)

func success() doc { return doc{"success": true} }
