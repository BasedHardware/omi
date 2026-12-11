// Package insightstore implements the Insights storage port over Firestore.
package insightstore

import (
	"context"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/insights"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const batchSize = 500

// Store implements owner-scoped Insights operations.
type Store struct {
	docs   *docstore.Store
	clock  clock.Clock
	id     func() string
	cursor cursorCodec
}

// New binds the fenced store, clock, ID source, and cursor configuration.
func New(docs *docstore.Store, clk clock.Clock, id func() string, cursorSecret string, cursorTTL time.Duration) *Store {
	return &Store{docs: docs, clock: clk, id: id, cursor: cursorCodec{key: []byte(cursorSecret), ttl: cursorTTL}}
}

func storageFailure(err error, detail string) error {
	if err == nil {
		return nil
	}
	if errors.Is(err, docstore.ErrOwnerDeleting) || errors.Is(err, context.Canceled) || errors.Is(err, context.DeadlineExceeded) {
		return err
	}
	return insights.Refuse(500, insights.Unavailable, detail)
}

func equal(field string, value any) docstore.Filter {
	return docstore.Filter{Field: field, Operator: "==", Value: value}
}

func child(parent, collection, id string) (docstore.Ref, error) {
	return docstore.Doc("users", parent, collection, id)
}

func rowID(path string) string {
	return path[strings.LastIndexByte(path, '/')+1:]
}

func resume(scan *docstore.GroupScan, last docstore.ScanRow) {
	scan.Offset = 0
	scan.AfterPath = last.Path
	scan.After = make([]any, len(scan.Orders))
	for i, order := range scan.Orders {
		scan.After[i] = last.Fields[order.Field]
	}
}
