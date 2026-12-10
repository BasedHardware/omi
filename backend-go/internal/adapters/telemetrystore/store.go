// Package telemetrystore fills the telemetry unit's ports: the document store for batches,
// aggregates, feedback, CSAT, preferences and announcements, Redis for the fleet limiter,
// and the process-local metric series.
//
// Every write for a tenant runs inside docstore.Fenced, so an owner whose account is being
// deleted gets nothing written. Decisions are the unit's pure rules; this package reads,
// calls a rule and writes. The stored shapes are the Python backend's, field for field.
package telemetrystore

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// The collections, named as backend/database/client_telemetry.py, device_signals.py,
// feedback.py, csat.py and announcements.py name them.
const (
	rateCollection        = "client_telemetry_rate"
	dedupCollection       = "client_telemetry_dedup"
	observationCollection = "client_telemetry_observations"
	attemptCollection     = "client_telemetry_attempts"
	dayCollection         = "client_telemetry_days"
	shardCollection       = "client_telemetry_day_shards"
	rosterCollection      = "client_telemetry_channel_roster"
	membershipCollection  = "client_telemetry_signal_memberships"
	hourShardCollection   = "client_telemetry_signal_hour_shards"
	feedbackCollection    = "feedback_events"
	csatConfigCollection  = "csat_config"
	csatRatingCollection  = "csat_ratings"
	announcements         = "announcements"
	dismissals            = "dismissed_announcements"
	users                 = "users"
)

// Store implements the unit's document ports.
type Store struct {
	docs  *docstore.Store
	clock clock.Clock

	mu       sync.Mutex
	config   rules.CSATConfig
	configAt time.Time
}

// New returns the store; c times the CSAT configuration cache. docs may be nil, which is
// how apid builds the unit when it only prints its routes: every operation then reports
// the store unavailable.
func New(docs *docstore.Store, c clock.Clock) (*Store, error) {
	if c == nil {
		return nil, errors.New("telemetrystore: a clock is required")
	}
	return &Store{docs: docs, clock: c}, nil
}

// errNotOpened is what an operation reports when the store was built without the
// dependency it needs.
var errNotOpened = fmt.Errorf("%w: the document store is not opened", telemetry.ErrUnavailable)

func (s *Store) fenced(ctx context.Context, live docstore.Live, owner string, fn func(*docstore.Tx) error) error {
	if s.docs == nil {
		return errNotOpened
	}
	return s.docs.Fenced(ctx, live, owner, fn)
}

func (s *Store) fencedRead(ctx context.Context, live docstore.Live, owner string, fn func(*docstore.Tx) error) error {
	if s.docs == nil {
		return errNotOpened
	}
	return s.docs.FencedRead(ctx, live, owner, fn)
}

func (s *Store) collection(ctx context.Context, scan docstore.GroupScan) ([]docstore.ScanRow, error) {
	if s.docs == nil {
		return nil, errNotOpened
	}
	return s.docs.ScanCollection(ctx, scan)
}

// ErrNeedsGlobalWrites is returned by the six operations that write documents belonging to
// no tenant. docstore has no transaction for those yet; the request is
// docs/ports/telemetry/requests/docstore-global.md.
var ErrNeedsGlobalWrites = fmt.Errorf("%w: needs a docstore transaction for documents with no tenant", telemetry.ErrUnavailable)

// fault classifies what a store call returned. An owner being deleted, a caller that is
// gone and the unit's own named outcomes pass through; anything else is a store fault.
func fault(err error) error {
	var refusal *rules.ContractError
	switch {
	case err == nil:
		return nil
	case errors.Is(err, docstore.ErrOwnerDeleting), errors.Is(err, docstore.ErrOwnerMismatch),
		errors.Is(err, context.Canceled), errors.Is(err, context.DeadlineExceeded),
		errors.Is(err, telemetry.ErrConflict), errors.Is(err, telemetry.ErrExists),
		errors.Is(err, telemetry.ErrBindingUnavailable), errors.As(err, &refusal):
		return err
	}
	return fmt.Errorf("%w: %w", telemetry.ErrUnavailable, err)
}

// get reads one document as a map; a document that is absent is nil.
func get(tx *docstore.Tx, collection, id string, more ...string) (map[string]any, docstore.Ref, error) {
	ref, err := docstore.Doc(collection, id, more...)
	if err != nil {
		return nil, docstore.Ref{}, err
	}
	var doc map[string]any
	found, err := tx.Get(ref, &doc)
	if err != nil || !found {
		return nil, ref, err
	}
	if doc == nil {
		doc = map[string]any{}
	}
	return doc, ref, nil
}

// storable replaces JSON number literals, which the store would keep as text, with numbers.
func storable(value any) any {
	switch v := value.(type) {
	case json.Number:
		if rules.IsIntegerLiteral(v) {
			if out, err := strconv.ParseInt(v.String(), 10, 64); err == nil {
				return out
			}
		}
		out, err := strconv.ParseFloat(v.String(), 64)
		if err != nil {
			// Not a number the store can hold as one: keep the literal.
			return v.String()
		}
		return out
	case map[string]any:
		out := make(map[string]any, len(v))
		for key, item := range v {
			out[key] = storable(item)
		}
		return out
	case []any:
		out := make([]any, len(v))
		for index, item := range v {
			out[index] = storable(item)
		}
		return out
	}
	return value
}

// as returns value as a T, or T's zero value when it is not one.
func as[T any](value any) T {
	out, ok := value.(T)
	if !ok {
		var zero T
		return zero
	}
	return out
}

// row reads the document of a root collection whose id is id, through the field Python
// stores equal to the id; found is false when there is none. docstore has no point read for a document
// with no tenant, so this is one bounded, projected equality query. A document whose field
// does not equal its id is not found here.
func (s *Store) row(ctx context.Context, collection, field, id string, fields []string) (doc map[string]any, found bool, err error) {
	rows, err := s.collection(ctx, docstore.GroupScan{
		Collection: collection, Filters: []docstore.Filter{equal(field, id)}, Fields: fields, Limit: scanPage,
	})
	if err != nil {
		return nil, false, err
	}
	for _, candidate := range rows {
		if lastSegment(candidate.Path) == id {
			return candidate.Fields, true, nil
		}
	}
	return nil, false, nil
}

func lastSegment(path string) string {
	return path[strings.LastIndex(path, "/")+1:]
}
