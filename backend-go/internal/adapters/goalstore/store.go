// Package goalstore implements Firestore goal and score operations.
package goalstore

import (
	"context"
	"errors"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Invalidator brackets a write that can affect cached task lists.
type Invalidator interface {
	Begin(context.Context, string) func(context.Context, bool)
}

// Store uses Firestore for goals, scores and workflow receipts.
type Store struct {
	Lists *redisx.Client
	docs  *docstore.Store
	clock clock.Clock
	id    func() string
	cache Invalidator
}

// New wires the goal adapter without opening connections.
func New(docs *docstore.Store, clock clock.Clock, id func() string, cache Invalidator) *Store {
	return &Store{docs: docs, clock: clock, id: id, cache: cache}
}

func unavailable(err error) error {
	if err == nil {
		return nil
	}
	var response *apix.Error
	switch {
	case errors.As(err, &response), errors.Is(err, context.Canceled), errors.Is(err, context.DeadlineExceeded):
		return err
	case errors.Is(err, docstore.ErrOwnerDeleting):
		return err
	case errors.Is(err, docstore.ErrExists):
		return conflict("Goal already exists")
	default:
		return goals.Refuse(503, goals.Unavailable, "Goal storage unavailable")
	}
}

func missing() error               { return goals.Refuse(404, goals.NotFound, "Goal not found") }
func conflict(detail string) error { return goals.Refuse(409, goals.Conflict, detail) }

func goalRef(owner, id string) (docstore.Ref, error) {
	return docstore.Doc("users", owner, "goals", id)
}

func rowID(row docstore.ScanRow) string {
	return row.Path[strings.LastIndexByte(row.Path, '/')+1:]
}

func equal(field string, v any) docstore.Filter {
	return docstore.Filter{Field: field, Operator: "==", Value: v}
}

func scanAll[P any](scanChildren func(P, docstore.GroupScan) ([]docstore.ScanRow, error), parent P, scan docstore.GroupScan) ([]docstore.ScanRow, error) {
	scan.Limit = 200
	result := make([]docstore.ScanRow, 0)
	for {
		rows, err := scanChildren(parent, scan)
		if err != nil {
			return nil, err
		}
		result = append(result, rows...)
		if len(rows) < scan.Limit {
			return result, nil
		}
		scan, err = scan.AfterRow(rows[len(rows)-1])
		if err != nil {
			return nil, err
		}
	}
}
