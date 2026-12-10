// Package actionitemstore implements the action-items unit's ports against Firestore, Redis
// and the job queue.
//
// Every tenant read runs in docstore.FencedRead and every write in docstore.Fenced, so an
// account being deleted is refused by the store in the same atomic step. Every write is
// also bracketed by Python's Redis writer ticket and followed by the list-version bump, and
// is preceded by the effects job that reconciles derived stores: there is no write method
// that skips any of the three (see README.md).
package actionitemstore

import (
	"context"
	"crypto/rand"
	"errors"
	"fmt"
	"math/big"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Collection names under users/{uid}. They are Python's.
const (
	itemsCollection         = "action_items"
	controlCollection       = "task_intelligence_control"
	controlDocument         = "state"
	conversationsCollection = "conversations"
	removalsCollection      = "conversations_v3_undo_removals"
)

// The refusals this store reports are the unit's own, so its handlers match them directly.
var (
	ErrSourceUnavailable    = actionitems.ErrSourceUnavailable
	ErrContention           = actionitems.ErrContention
	ErrGrantReadUnavailable = actionitems.ErrGrantReadUnavailable
	ErrShareUnavailable     = actionitems.ErrShareUnavailable
)

// Tenants is the part of the queue the effects protocol needs: an admission under the
// tenant's erasure barrier. *queue.Store is the implementation.
type Tenants interface {
	Tenant(ctx context.Context, tenant string, fn func(*queue.Scope) error) error
}

// Config is the store's typed configuration, read once by the binary.
type Config struct {
	// SourceLinks is ACTION_ITEM_SOURCE_LINKS_ENABLED: validate every source conversation
	// of a new task. When false only a conversation with a pending removal is checked.
	SourceLinks bool
	// CacheTTL is ACTION_ITEMS_LIST_CACHE_TTL_SECONDS; zero disables the page cache.
	CacheTTL time.Duration
	// RedisTimeout bounds each best-effort Redis call. Python uses 100 ms.
	RedisTimeout time.Duration
	// NewID returns a new document id; nil means a random 20-character id.
	NewID func() (string, error)
}

// Store is the unit's adapter. It is safe for concurrent use.
type Store struct {
	docs  *docstore.Store
	redis *redisx.Client
	queue Tenants
	clock clock.Clock
	cfg   Config
}

// New returns a store over the given systems. It opens nothing and checks nothing: a binary
// that only prints its routes passes nil systems, and no method is called on such a store.
func New(docs *docstore.Store, redis *redisx.Client, tenants Tenants, c clock.Clock, cfg Config) *Store {
	if cfg.RedisTimeout <= 0 {
		cfg.RedisTimeout = 100 * time.Millisecond
	}
	if cfg.NewID == nil {
		cfg.NewID = randomID
	}
	return &Store{docs: docs, redis: redis, queue: tenants, clock: c, cfg: cfg}
}

const idAlphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"

// randomID returns a document id in the form the Firestore clients generate: 20 characters
// from the 62 letters and digits.
func randomID() (string, error) {
	out := make([]byte, 20)
	limit := big.NewInt(int64(len(idAlphabet)))
	for i := range out {
		n, err := rand.Int(rand.Reader, limit)
		if err != nil {
			return "", fmt.Errorf("generate document id: %w", err)
		}
		out[i] = idAlphabet[n.Int64()]
	}
	return string(out), nil
}

func itemRef(owner, id string) (docstore.Ref, error) {
	return docstore.Doc("users", owner, itemsCollection, id)
}

func ownerRef(owner string) (docstore.Ref, error) { return docstore.Doc("users", owner) }

// getItem reads one row inside a fenced transaction. An id that cannot name a document
// (empty, or containing a slash) is reported as absent: no such row can exist.
func getItem(tx *docstore.Tx, owner, id string) (rules.Fields, bool, error) {
	ref, err := itemRef(owner, id)
	if errors.Is(err, docstore.ErrPath) {
		return nil, false, nil
	}
	if err != nil {
		return nil, false, err
	}
	var fields map[string]any
	found, err := tx.Get(ref, &fields)
	if err != nil || !found {
		return nil, false, err
	}
	if fields == nil {
		fields = map[string]any{}
	}
	return rules.Fields(fields), true, nil
}

// Get reads one stored row. The row is returned as stored; the caller normalizes it.
func (s *Store) Get(ctx context.Context, call apix.Call, id string) (rules.Fields, bool, error) {
	var fields rules.Fields
	var found bool
	err := s.read(ctx, call, func(tx *docstore.Tx) error {
		var err error
		fields, found, err = getItem(tx, call.Tenant(), id)
		return err
	})
	return fields, found, err
}

// GetMany reads rows by id in one snapshot. The result has one entry per id, in order; a
// nil entry is a row that does not exist.
func (s *Store) GetMany(ctx context.Context, call apix.Call, ids []string) ([]rules.Fields, error) {
	out := make([]rules.Fields, len(ids))
	err := s.read(ctx, call, func(tx *docstore.Tx) error {
		for i, id := range ids {
			fields, found, err := getItem(tx, call.Tenant(), id)
			if err != nil {
				return err
			}
			out[i] = nil
			if found {
				out[i] = fields
			}
		}
		return nil
	})
	return out, err
}

// ConversationState is the unit's view of a conversation.
type ConversationState = actionitems.ConversationState

// Conversation reads the gate fields of one conversation.
func (s *Store) Conversation(ctx context.Context, call apix.Call, id string) (ConversationState, error) {
	var state ConversationState
	err := s.read(ctx, call, func(tx *docstore.Tx) error {
		var err error
		state, err = conversationState(tx, call.Tenant(), id)
		return err
	})
	return state, err
}

func conversationState(tx *docstore.Tx, owner, id string) (ConversationState, error) {
	ref, err := docstore.Doc("users", owner, conversationsCollection, id)
	if errors.Is(err, docstore.ErrPath) {
		return ConversationState{}, nil
	}
	if err != nil {
		return ConversationState{}, err
	}
	var fields map[string]any
	found, err := tx.Get(ref, &fields)
	if err != nil || !found {
		return ConversationState{}, err
	}
	row := rules.Fields(fields)
	visible := !rules.Truthy(row["deleted"]) && !rules.Truthy(row["recording"])
	return ConversationState{Visible: visible, Locked: visible && row.Locked()}, nil
}

// read runs fn as one fenced read of the caller's own documents.
func (s *Store) read(ctx context.Context, call apix.Call, fn func(tx *docstore.Tx) error) error {
	return fenced(s.docs.FencedRead(ctx, call, call.Tenant(), fn))
}

// fenced turns the store's own refusal of a deleting owner into the unit's.
func fenced(err error) error {
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return errors.Join(actionitems.ErrOwnerDeleting, err)
	}
	return err
}

// classifyWrite turns a docstore failure into this package's contention sentinel where it
// is one, and leaves every other error as it is.
func classifyWrite(err error) error {
	if failed, ok := errors.AsType[*docstore.CallError](err); ok && failed.Code == "Aborted" {
		return errors.Join(ErrContention, err)
	}
	return fenced(err)
}
