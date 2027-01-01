// Package chatsessionstore implements the owner-fenced chat session draft.
package chatsessionstore

import (
	"context"
	"errors"
	"strings"
	"sync"
	"time"

	"google.golang.org/api/identitytoolkit/v1"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

const (
	maxScanRows = 5000
	sessions    = "chat_sessions"
	messages    = "messages"
)

// Store owns the Firestore projection and deletion fence for these routes.
type Store struct {
	metrics     *chatMetrics
	activityMu  sync.Mutex
	activityDay string
	seen        map[string]bool
	order       []string
	docs        *docstore.Store
	clock       clock.Clock
	id          func() string
	codec       *crypt.Codec
	// thumbs signs chat file thumbnails at read time; the zero value can sign nothing.
	thumbs             *Thumbnails
	results            *redisx.Client
	directory          *identitytoolkit.Service
	shareBase, project string
	// DeleteProviderFile returns the provider HTTP status (zero on transport failure).
	// A nil operation keeps scrubbed records for account wipe, as a missing client does in Python.
	DeleteProviderFile func(context.Context, string) int
	SessionCohort      func(docstore.TenantReadTx, string) bool
	HistoryHidden      func(docstore.TenantReadTx, map[string]any, string, string, string, time.Time) bool
	HistoryPayload     func(context.Context, apix.Call) string
}

// New takes a deployment-validated codec or nil when enhanced reads are gated.
func New(docs *docstore.Store, clock clock.Clock, id func() string, codec *crypt.Codec) *Store {
	return &Store{docs: docs, clock: clock, id: id, codec: codec, thumbs: &Thumbnails{}}
}

// WithThumbnails signs chat file thumbnails with t, as Python's read path does.
func (s *Store) WithThumbnails(t *Thumbnails) *Store {
	s.thumbs = t
	return s
}

func internalFailure() error {
	return &apix.Error{Status: 500, Reason: chatsessions.StoreFailed, Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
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

// Count subtracts reported messages from the total. TenantReadTx lacks
// aggregates, so keep both counts in the same owner-checked
// read-only snapshot to avoid streaming the entire message collection.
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
