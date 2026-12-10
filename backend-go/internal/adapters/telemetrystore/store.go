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

// Lookup is a non-transactional point read of documents that belong to no tenant.
// *docstore.Reader is one.
type Lookup interface {
	Lookup(ctx context.Context, refs []docstore.Ref) ([]docstore.Snapshot, error)
}

// Store implements the unit's document ports.
type Store struct {
	docs  *docstore.Store
	read  Lookup
	clock clock.Clock

	mu       sync.Mutex
	config   rules.CSATConfig
	configAt time.Time
}

// New returns the store. read serves the documents that belong to no tenant (aggregates,
// the roster, the CSAT configuration, one announcement); c times the configuration cache.
func New(docs *docstore.Store, read Lookup, c clock.Clock) (*Store, error) {
	if docs == nil || read == nil || c == nil {
		return nil, errors.New("telemetrystore: a store, a reader and a clock are required")
	}
	return &Store{docs: docs, read: read, clock: c}, nil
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
		out, _ := strconv.ParseFloat(v.String(), 64)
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

func lastSegment(path string) string {
	return path[strings.LastIndex(path, "/")+1:]
}

// lookup reads documents in chunks of the reader's limit, in order.
func (s *Store) lookup(ctx context.Context, refs []docstore.Ref) ([]docstore.Snapshot, error) {
	out := make([]docstore.Snapshot, 0, len(refs))
	for start := 0; start < len(refs); start += 100 {
		page, err := s.read.Lookup(ctx, refs[start:min(start+100, len(refs))])
		if err != nil {
			return nil, err
		}
		out = append(out, page...)
	}
	return out, nil
}
