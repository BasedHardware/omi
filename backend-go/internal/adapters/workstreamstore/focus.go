// Package workstreamstore implements the workflow API’s Firestore ports.
package workstreamstore

import (
	"context"
	"errors"
	"path"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const focusCollection = "focus_sessions"

// Store holds the fenced Firestore adapter and request-independent inputs.
type Store struct {
	attention AttentionConfig
	docs      *docstore.Store
	clock     clock.Clock
	newID     func() (string, error)
}

// New constructs the adapter with a clock and an optional ID source.
func New(docs *docstore.Store, c clock.Clock, newID func() (string, error)) *Store {
	if newID == nil {
		newID = func() (string, error) {
			id, err := uuid.NewRandom()
			return id.String(), err
		}
	}
	return &Store{docs: docs, clock: c, newID: newID}
}

// CreateFocus inserts an owner-scoped focus session.
func (s *Store) CreateFocus(ctx context.Context, call apix.Call, in workstreams.FocusInput) (workstreams.FocusSession, error) {
	id, err := s.newID()
	if err != nil {
		return workstreams.FocusSession{}, err
	}
	owner := call.Tenant()
	ref, err := docstore.Doc("users", owner, focusCollection, id)
	if err != nil {
		return workstreams.FocusSession{}, err
	}
	session := workstreams.FocusSession{ID: id, Status: in.Status, App: in.App, Description: in.Description, Message: in.Message,
		CreatedAt: s.clock.Now().UTC().Truncate(time.Microsecond), Duration: in.Duration}
	err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		return tx.Create(ref, map[string]any{
			"id": session.ID, "status": session.Status, "app_or_site": session.App, "description": session.Description,
			"message": session.Message, "created_at": session.CreatedAt, "duration_seconds": session.Duration,
		})
	})
	return session, err
}

// DeleteFocus checks existence and removes a session in one fenced transaction.
func (s *Store) DeleteFocus(ctx context.Context, call apix.Call, id string) error {
	owner := call.Tenant()
	ref, err := docstore.Doc("users", owner, focusCollection, id)
	if errors.Is(err, docstore.ErrPath) {
		return workstreams.ErrFocusMissing
	}
	if err != nil {
		return err
	}
	return s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		var row map[string]any
		exists, err := tx.Get(ref, &row)
		if err != nil {
			return err
		}
		if !exists {
			return workstreams.ErrFocusMissing
		}
		return tx.Delete(ref)
	})
}

// ListFocus reads a page and its deletion marker from one snapshot.
func (s *Store) ListFocus(ctx context.Context, call apix.Call, page workstreams.FocusPage) ([]workstreams.FocusSession, error) {
	owner := call.Tenant()
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return nil, err
	}
	var sessions []workstreams.FocusSession
	err = s.docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		sessions = []workstreams.FocusSession{}
		scan := docstore.GroupScan{
			Collection: focusCollection, Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}},
			DocumentIDDescending: true, Fields: []string{"created_at", "status", "app_or_site", "description", "message", "duration_seconds"},
		}
		if !page.Day.IsZero() {
			scan.Filters = []docstore.Filter{
				{Field: "created_at", Operator: ">=", Value: page.Day},
				{Field: "created_at", Operator: "<", Value: page.Day.AddDate(0, 0, 1)},
			}
		}
		return scanFocus(tx, parent, scan, page, &sessions)
	})
	return sessions, err
}

func scanFocus(tx *docstore.Tx, parent docstore.Ref, scan docstore.GroupScan, page workstreams.FocusPage, sessions *[]workstreams.FocusSession) error {
	skip, remaining := page.Offset, workstreams.FocusScanLimit
	if skip <= 500 {
		scan.Offset = skip
		skip = 0
	}
	for remaining > 0 && len(*sessions) < page.Limit {
		scan.Limit = min(500, remaining, page.Limit-len(*sessions)+min(skip, 500))
		rows, err := tx.ScanChildren(parent, scan)
		if err != nil {
			return err
		}
		for _, row := range rows {
			if skip > 0 {
				skip--
				continue
			}
			remaining--
			if len(row.Fields) > 0 {
				*sessions = append(*sessions, workstreams.NormalizeFocus(path.Base(row.Path), row.Fields))
			}
		}
		if len(rows) < scan.Limit {
			break
		}
		last := rows[len(rows)-1]
		scan.AfterPath = last.Path
		scan.After = []any{last.Fields["created_at"]}
		scan.Offset = 0
	}
	return nil
}
