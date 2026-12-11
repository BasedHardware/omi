// Package chatsessionstore implements the owner-fenced chat session draft.
package chatsessionstore

import (
	"context"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	sessions = "chat_sessions"
	messages = "messages"
)

// Store owns the Firestore projection and deletion fence for these routes.
type Store struct {
	docs  *docstore.Store
	clock clock.Clock
	id    func() string
	codec *crypt.Codec
}

// New takes a deployment-validated codec or nil when enhanced reads are gated.
func New(docs *docstore.Store, clock clock.Clock, id func() string, codec *crypt.Codec) *Store {
	return &Store{docs: docs, clock: clock, id: id, codec: codec}
}

func storageError(err error) error {
	_, refused := errors.AsType[*apix.Error](err)
	switch {
	case err == nil, refused, errors.Is(err, docstore.ErrOwnerDeleting),
		errors.Is(err, context.Canceled), errors.Is(err, context.DeadlineExceeded):
		return err
	default:
		return &apix.Error{Status: 503, Reason: chatsessions.StoreFailed, Detail: "Chat storage unavailable"}
	}
}

func sessionMissing() error {
	return &apix.Error{Status: 404, Reason: chatsessions.SessionMissing, Detail: "Chat session not found"}
}

func equal(field string, value any) docstore.Filter {
	return docstore.Filter{Field: field, Operator: "==", Value: value}
}

func rowID(row docstore.ScanRow) string {
	return row.Path[strings.LastIndexByte(row.Path, '/')+1:]
}

func advance(scan *docstore.GroupScan, row docstore.ScanRow) {
	scan.AfterPath = row.Path
	scan.After = scan.After[:0]
	for _, order := range scan.Orders {
		scan.After = append(scan.After, row.Fields[order.Field])
	}
}

func optionalText(value any) *string {
	if text, ok := value.(string); ok {
		return &text
	}
	return nil
}

func aliases(fields map[string]any) *string {
	if app := optionalText(fields["app_id"]); app != nil {
		return app
	}
	return optionalText(fields["plugin_id"])
}

func textOr(value any, fallback string) string {
	if text, ok := value.(string); ok && text != "" {
		return text
	}
	return fallback
}

func integer(value any) int64 {
	if number, ok := value.(int64); ok {
		return number
	}
	return 0
}

func datetime(value any) time.Time {
	switch v := value.(type) {
	case time.Time:
		return v
	case string:
		if t, err := time.Parse(time.RFC3339Nano, v); err == nil {
			return t
		}
	}
	return time.Time{}
}

func (s *Store) now() time.Time { return s.clock.Now().UTC().Truncate(time.Microsecond) }

// Count counts the owner's total messages minus reported rows.
func (s *Store) Count(ctx context.Context, call apix.Call, _ struct{}) (chatsessions.Count, error) {
	owner := call.Tenant()
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return chatsessions.Count{}, storageError(err)
	}
	var count chatsessions.Count
	err = s.docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		total, countErr := tx.CountChildren(ctx, parent, messages)
		if countErr != nil {
			return countErr
		}
		reported, countErr := tx.CountChildren(ctx, parent, messages, equal("reported", true))
		count.Count = max(0, total-reported)
		return countErr
	})
	return count, storageError(err)
}
