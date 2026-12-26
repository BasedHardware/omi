// Package conversationwritestore commits conversation edits and their durable effects.
package conversationwritestore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversationwrites"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversationwrites/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// DirtyPlan holds a Dream mark prepared before any transaction writes.
type DirtyPlan interface {
	Stage(tx *docstore.Tx, conversationID string) error
}

// DreamDirty plans in the read phase. A nil plan represents a cohort no-op.
type DreamDirty interface {
	Plan(context.Context, *docstore.Tx, string) (DirtyPlan, error)
}

// Store owns the fenced edit and search intent.
type Store struct {
	Docs          *docstore.Store
	Clock         clock.Clock
	Dream         DreamDirty
	SearchIntents bool
}

// IndexedEditsReady reports whether the Dream and search gates are satisfied.
func (s Store) IndexedEditsReady() bool {
	return s.Dream != nil && s.SearchIntents
}

// Apply commits an edit and returns its projected row.
func (s Store) Apply(ctx context.Context, call apix.Call, edit conversationwrites.Edit, render conversationwrites.ViewFunc) (conversationwrites.Committed, error) {
	owner := call.Tenant()
	ref, err := docstore.Doc("users", owner, "conversations", edit.ID)
	if err != nil {
		return conversationwrites.Committed{}, rules.ErrMissing
	}
	tombstone, err := docstore.Doc("users", owner, "deleted_conversations", edit.ID)
	if err != nil {
		return conversationwrites.Committed{}, rules.ErrMissing
	}
	var committed map[string]any
	commitTime, err := s.Docs.FencedCommitTime(ctx, call, owner, func(tx *docstore.Tx) error {
		tombstoned, readErr := tx.Get(tombstone, &struct{}{})
		if readErr != nil {
			return readErr
		}
		if tombstoned {
			return rules.ErrMissing
		}
		var row map[string]any
		version, readErr := tx.GetVersion(ref, &row)
		if readErr != nil {
			return readErr
		}
		if playback.Quarantined(row) {
			return rules.ErrMissing
		}
		if refusal := rules.Valid(row, !version.IsZero(), owner); refusal != nil {
			return refusal
		}
		fields, stageErr := s.stage(ctx, tx, owner, edit, ref, version, row)
		if stageErr != nil {
			return stageErr
		}
		for path, value := range fields {
			project(row, path, value)
		}
		committed = row
		if render != nil {
			committed, stageErr = render.Project(row, edit.Kind)
		}
		return stageErr
	})
	if err != nil {
		return conversationwrites.Committed{}, err
	}
	return conversationwrites.Committed{Fields: committed, Version: commitTime}, nil
}

func (s Store) stage(ctx context.Context, tx *docstore.Tx, owner string, edit conversationwrites.Edit, ref docstore.Ref, version time.Time, row map[string]any) (map[string]any, error) {
	dream := edit.Kind == conversationwrites.Title || edit.Kind == conversationwrites.Summary || edit.Kind == conversationwrites.Events
	if dream && !s.IndexedEditsReady() {
		return nil, errors.New("conversation write effects unavailable")
	}
	now := s.Clock.Now().UTC()
	fields, err := patch(edit, owner, row, now)
	if err != nil {
		return nil, err
	}
	var plan DirtyPlan
	if dream {
		plan, err = s.Dream.Plan(ctx, tx, owner)
		if err != nil {
			return nil, err
		}
	}
	if err := stageHome(tx, owner, edit.ID, ref, fields, version); err != nil {
		return nil, err
	}
	if plan != nil {
		if err := plan.Stage(tx, edit.ID); err != nil {
			return nil, err
		}
	}
	if edit.Kind == conversationwrites.Title || edit.Kind == conversationwrites.Events ||
		(edit.Kind == conversationwrites.Summary && edit.AppID == nil) {
		if err := stageIntent(tx, owner, edit.ID, now); err != nil {
			return nil, err
		}
	}
	return fields, nil
}

func patch(edit conversationwrites.Edit, uid string, row map[string]any, now time.Time) (map[string]any, error) {
	switch edit.Kind {
	case conversationwrites.Title:
		return rules.Title(edit.Text), nil
	case conversationwrites.Starred:
		return rules.Starred(edit.Starred), nil
	case conversationwrites.Visibility:
		fields := map[string]any{"visibility": edit.Text, "owner_uid": uid}
		if edit.Text == "private" {
			fields["owner_uid"] = docstore.DeleteField
		}
		return fields, nil
	case conversationwrites.Summary:
		if edit.AppID == nil {
			fields := rules.Overview(row, edit.Text, now)
			fields["structured.sections"] = docstore.DeleteField
			return fields, nil
		}
		results, ok := row["apps_results"].([]any)
		if !ok {
			return nil, rules.ErrAppMissing
		}
		results, err := rules.AppSummary(results, *edit.AppID, edit.Text)
		return map[string]any{"apps_results": results, "updated_at": now}, err
	case conversationwrites.Events:
		return eventsPatch(row, edit)
	default:
		return nil, errors.New("unknown conversation edit")
	}
}

func eventsPatch(row map[string]any, edit conversationwrites.Edit) (map[string]any, error) {
	revision, err := uuid.NewRandom()
	if err != nil {
		return nil, err
	}
	structured, ok := row["structured"].(map[string]any)
	if !ok {
		return nil, errors.New("invalid conversation structure")
	}
	var events []any
	if raw, present := structured["events"]; present {
		events, ok = raw.([]any)
		if !ok {
			return nil, errors.New("invalid conversation events")
		}
	}
	updated, err := rules.Events(events, edit.Indices, edit.Values)
	if err != nil {
		return nil, err
	}
	return map[string]any{"structured.events": updated,
		"user_events_revision": hex.EncodeToString(revision[:])}, nil
}

func stageIntent(tx *docstore.Tx, uid, id string, now time.Time) error {
	ref, err := intentRef(uid, id)
	if err != nil {
		return err
	}
	revision, err := uuid.NewRandom()
	if err != nil {
		return err
	}
	return tx.Merge(ref, map[string]any{"uid": uid, "conversation_id": id, "requested_revision": hex.EncodeToString(revision[:]),
		"requested_at": docstore.ServerTimestamp, "due_at": now})
}

func intentRef(uid, id string) (docstore.Ref, error) {
	digest := sha256.Sum256([]byte("search-index\x00" + uid + "\x00" + id))
	return docstore.Doc("conversation_search_index_jobs", hex.EncodeToString(digest[:20]))
}

func project(row map[string]any, path string, value any) {
	if head, child, nested := strings.Cut(path, "."); nested {
		fields, ok := row[head].(map[string]any)
		if !ok || fields == nil {
			fields = map[string]any{}
			row[head] = fields
		}
		row, path = fields, child
	}
	if value == docstore.DeleteField {
		delete(row, path)
		return
	}
	row[path] = value
}
