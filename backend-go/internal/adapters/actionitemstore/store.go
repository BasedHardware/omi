// Package actionitemstore implements the action-items unit's ports against Firestore, Redis
// and the job queue.
//
// Tenant reads use ReadTenant or FencedRead for aggregations and every write in docstore.Fenced, so an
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
	"github.com/BasedHardware/omi/backend-go/internal/playback"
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
	// SyncConversation refreshes the conversation search projection after a mirror commit.
	SyncConversation func(context.Context, apix.Call, string)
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

// A mutation must inspect the same snapshot it writes. Adapt its Get to
// the relative paths used by TenantReadTx.
type tenantGet func([]string, any) (bool, error)

func mutationGet(tx *docstore.Tx, owner string) tenantGet {
	return func(path []string, dst any) (bool, error) {
		ref, err := docstore.Doc("users", owner, path...)
		if err != nil {
			return false, err
		}
		return tx.Get(ref, dst)
	}
}

func visibleItem(get tenantGet, id string) (rules.Fields, bool, error) {
	row, found, err := getItem(get, id)
	if err != nil || !found || row.Hidden() || row.Deleted() {
		return nil, false, err
	}
	if source := row.Text(rules.FieldConversationID); source != "" {
		var marker map[string]any
		gone, err := get([]string{"deleted_conversations", source}, &marker)
		if err != nil {
			return nil, false, errors.Join(docstore.ErrDeletionsUnread, err)
		}
		if gone {
			return nil, false, nil
		}
	}
	return row, true, nil
}

func getItem(get tenantGet, id string) (rules.Fields, bool, error) {
	var fields map[string]any
	found, err := get([]string{itemsCollection, id}, &fields)
	if errors.Is(err, docstore.ErrPath) {
		return nil, false, nil
	}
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
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var err error
		fields, found, err = visibleItem(tx.Get, id)
		return err
	})
	return fields, found, err
}

// GetMany reads rows by id in one snapshot. The result has one entry per id, in order; a
// nil entry is a row that does not exist.
func (s *Store) GetMany(ctx context.Context, call apix.Call, ids []string) ([]rules.Fields, error) {
	return s.getMany(ctx, call, ids, getItem)
}

// ShareItems checks each source in the same snapshot as its task.
func (s *Store) ShareItems(ctx context.Context, call apix.Call, ids []string) ([]rules.Fields, error) {
	return s.getMany(ctx, call, ids, visibleItem)
}

func (s *Store) getMany(ctx context.Context, call apix.Call, ids []string, read func(tenantGet, string) (rules.Fields, bool, error)) ([]rules.Fields, error) {
	out := make([]rules.Fields, len(ids))
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		for i, id := range ids {
			fields, found, err := read(tx.Get, id)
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
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var err error
		state, err = conversationState(tx.Get, id)
		if err == nil && state.Visible {
			gone, e := tx.PageDeletions([]string{id})
			if e != nil {
				return e
			}
			if gone[id] {
				state = ConversationState{}
			}
		}
		return err
	})
	return state, err
}

func conversationState(get tenantGet, id string) (ConversationState, error) {
	var fields map[string]any
	found, err := get([]string{conversationsCollection, id}, &fields)
	if errors.Is(err, docstore.ErrPath) {
		return ConversationState{}, nil
	}
	if err != nil || !found {
		return ConversationState{}, err
	}
	row := rules.Fields(fields)
	visible := !playback.Quarantined(fields) && !rules.Truthy(row["deleted"]) && !rules.Truthy(row["recording"])
	return ConversationState{Visible: visible, Locked: visible && row.Locked()}, nil
}

// TenantReadTx has no CountChildren. Keep counts and scans in one owner-fenced snapshot.
func (s *Store) readWithCounts(ctx context.Context, call apix.Call, fn func(tx *docstore.Tx, owner string) error) error {
	owner := call.Tenant()
	return s.docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error { return fn(tx, owner) })
}

// classifyWrite turns a docstore failure into this package's contention sentinel where it
// is one, and leaves every other error as it is.
func classifyWrite(err error) error {
	if failed, ok := errors.AsType[*docstore.CallError](err); ok && failed.Code == "Aborted" {
		return errors.Join(ErrContention, err)
	}
	return err
}
