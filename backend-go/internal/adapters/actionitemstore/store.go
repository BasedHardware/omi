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
	"slices"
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

// Get reads one task and, for a single-item response, checks its source marker.
func (s *Store) Get(ctx context.Context, call apix.Call, id string, checkSource bool) (rules.Fields, bool, error) {
	var fields rules.Fields
	var found bool
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var err error
		fields, found, err = getItem(tx.Get, id)
		if err != nil || !checkSource || !found || fields.Deleted() {
			return err
		}
		if raw := fields[rules.FieldConversationID]; raw != nil {
			if source, ok := raw.(string); !ok || !docstore.StorableID(source) {
				return actionitems.ErrMarkersUnavailable
			}
		}
		if visible, visErr := visibleRows(tx, []rules.Row{{ID: id, Fields: fields}}); visErr != nil {
			return visErr
		} else if len(visible) == 0 {
			fields, found = nil, false
		}
		return nil
	})
	return fields, found, err
}

// GetMany reads rows by id in one snapshot. The result has one entry per id, in order; a
// nil entry is a row that does not exist.
func (s *Store) GetMany(ctx context.Context, call apix.Call, ids []string) ([]rules.Fields, error) {
	out := make([]rules.Fields, len(ids))
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		for i, id := range ids {
			fields, found, err := getItem(tx.Get, id)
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
			removed, e := tx.DeletedConversations([]string{id})
			if e != nil {
				return actionitems.ErrMarkersUnavailable
			}
			if removed[id] {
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
	visible := !rules.Truthy(row["deleted"]) && !rules.Truthy(row["recording"]) && !playback.Quarantined(fields)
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

// Visible runs after pagination so hidden rows cannot pull the next page forward.
func (s *Store) Visible(ctx context.Context, call apix.Call, rows []rules.Row) ([]rules.Row, error) {
	var result []rules.Row
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var err error
		result, err = visibleRows(tx, rows)
		return err
	})
	return result, err
}

func visibleRows(tx docstore.TenantReadTx, rows []rules.Row) ([]rules.Row, error) {
	return filterSources(rows, func(ids []string) ([]docstore.Snapshot, error) { return tx.GetMany("deleted_conversations", ids) })
}

func filterSources(rows []rules.Row, read func([]string) ([]docstore.Snapshot, error)) ([]rules.Row, error) {
	groups, ids := collectSourceGroups(rows)
	removed, err := loadRemovedSources(ids, read)
	if err != nil {
		return nil, err
	}
	result := make([]rules.Row, 0, len(rows))
	for i, row := range rows {
		if sourceGroupVisible(row, groups[i], removed) {
			result = append(result, row)
		}
	}
	return result, nil
}

func collectSourceGroups(rows []rules.Row) ([][]string, []string) {
	var ids []string
	groups := make([][]string, len(rows))
	for i, row := range rows {
		group := rules.OtherSources(row.Fields)
		if raw := row.Fields[rules.FieldConversationID]; raw != nil {
			id, ok := raw.(string)
			if !ok {
				id = ""
			}
			group = append(group, id)
		}
		groups[i] = group
		for _, id := range group {
			if docstore.StorableID(id) {
				ids = append(ids, id)
			}
		}
	}
	return groups, ids
}

func loadRemovedSources(ids []string, read func([]string) ([]docstore.Snapshot, error)) (map[string]bool, error) {
	removed := map[string]bool{}
	for batch := range slices.Chunk(ids, 500) {
		markers, err := read(batch)
		if err != nil {
			return nil, actionitems.ErrMarkersUnavailable
		}
		for i, m := range markers {
			if m.Exists {
				removed[batch[i]] = rules.Truthy(m.Fields["kept_by_merge"]) || rules.Truthy(m.Fields["sync_merged_into"])
			}
		}
	}
	return removed, nil
}

func sourceGroupVisible(row rules.Row, group []string, removed map[string]bool) bool {
	if _, gone := removed[row.Fields.Text(rules.FieldConversationID)]; gone {
		return false
	}
	valid, live := true, len(group) == 0
	for _, id := range group {
		valid = valid && docstore.StorableID(id)
		merged, gone := removed[id]
		live = live || !gone || merged
	}
	return valid && live
}

func hideRemovedSources(tx *docstore.Tx, owner string, ids []string, rows []rules.Fields, hidden []bool) error {
	loaded, loadedIdx := visibleLoadedRows(ids, rows, hidden)
	if len(loaded) == 0 {
		return nil
	}
	groups, sourceIDs := collectSourceGroups(loaded)
	if len(sourceIDs) == 0 {
		return nil
	}
	removed, err := loadRemovedSources(uniqueStrings(sourceIDs), func(batch []string) ([]docstore.Snapshot, error) {
		return readTxDeletedMarkers(tx, owner, batch)
	})
	if err != nil {
		return err
	}
	for j, row := range loaded {
		if !sourceGroupVisible(row, groups[j], removed) {
			idx := loadedIdx[j]
			hidden[idx] = true
			rows[idx] = nil
		}
	}
	return nil
}

func visibleLoadedRows(ids []string, rows []rules.Fields, hidden []bool) ([]rules.Row, []int) {
	loaded := make([]rules.Row, 0, len(ids))
	loadedIdx := make([]int, 0, len(ids))
	for i, fields := range rows {
		if fields != nil && !hidden[i] {
			loaded = append(loaded, rules.Row{ID: ids[i], Fields: fields})
			loadedIdx = append(loadedIdx, i)
		}
	}
	return loaded, loadedIdx
}

func uniqueStrings(in []string) []string {
	seen := make(map[string]struct{}, len(in))
	out := make([]string, 0, len(in))
	for _, s := range in {
		if _, ok := seen[s]; !ok {
			seen[s] = struct{}{}
			out = append(out, s)
		}
	}
	return out
}

func readTxDeletedMarkers(tx *docstore.Tx, owner string, batch []string) ([]docstore.Snapshot, error) {
	parent, err := ownerRef(owner)
	if err != nil {
		return nil, err
	}
	refs := make([]docstore.Ref, len(batch))
	for i, id := range batch {
		ref, docErr := docstore.Doc("users", owner, "deleted_conversations", id)
		if docErr != nil {
			return nil, docErr
		}
		refs[i] = ref
	}
	existing, err := tx.ExistingChildren(parent, "deleted_conversations", refs)
	if err != nil {
		return nil, err
	}
	out := make([]docstore.Snapshot, len(batch))
	for i, ref := range refs {
		if fields, ok := existing[ref]; ok {
			out[i] = docstore.Snapshot{Exists: true, Fields: fields}
		}
	}
	return out, nil
}

// PendingSync returns the rows the reminders sync needs: up to 50 with a pending sync
// request that are not exported yet, and up to 100 already exported to Apple Reminders,
// newest update first. Soft-deleted rows are left out of both.
func (s *Store) PendingSync(ctx context.Context, call apix.Call) (pending, synced []rules.Row, err error) {
	owner := call.Tenant()
	parent, err := ownerRef(owner)
	if err != nil {
		return nil, nil, err
	}
	var held *ticket
	var changed bool
	err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		var txErr error
		pending, synced, changed, txErr = s.pendingSyncTx(ctx, tx, owner, parent, &held)
		return txErr
	})
	if held != nil {
		s.finishTicket(ctx, owner, *held)
	}
	if err == nil && changed {
		s.bumpListVersion(ctx, owner)
	}
	return pending, synced, err
}

func (s *Store) pendingSyncTx(ctx context.Context, tx *docstore.Tx, owner string, parent docstore.Ref, held **ticket) ([]rules.Row, []rules.Row, bool, error) {
	requested, err := scanItems(tx.ScanChildren, parent, itemScan{
		filters: []docstore.Filter{{Field: rules.FieldSyncRequested, Operator: "==", Value: true}},
		fields:  fullProjection(), maxDocs: 50,
	})
	if err != nil {
		return nil, nil, false, err
	}
	var pending []rules.Row
	for _, row := range rules.Live(requested) {
		if row.Fields[rules.FieldExported] != true {
			pending = append(pending, row)
		}
	}
	exported, err := scanItems(tx.ScanChildren, parent, itemScan{
		filters: []docstore.Filter{
			{Field: rules.FieldExportPlatform, Operator: "==", Value: "apple_reminders"},
			{Field: rules.FieldExported, Operator: "==", Value: true},
		},
		fields: fullProjection(), maxDocs: 100,
	})
	if err != nil {
		return nil, nil, false, err
	}
	synced := rules.SyncedOrder(rules.Live(exported))
	visible, err := visibleInTx(tx, owner, slices.Concat(pending, synced))
	if err != nil {
		return nil, nil, false, err
	}
	changed, err := s.clearHiddenPendingSync(ctx, tx, owner, pending, visible, held)
	if err != nil {
		return nil, nil, false, err
	}
	hidden := func(row rules.Row) bool { return !visible[row.ID] }
	return slices.DeleteFunc(pending, hidden), slices.DeleteFunc(synced, hidden), changed, nil
}

func visibleInTx(tx *docstore.Tx, owner string, rows []rules.Row) (map[string]bool, error) {
	shown, err := filterSources(rows, func(ids []string) ([]docstore.Snapshot, error) {
		markers := make([]docstore.Snapshot, len(ids))
		for i, id := range ids {
			m := &markers[i]
			var getErr error
			m.Exists, getErr = mutationGet(tx, owner)([]string{"deleted_conversations", id}, &m.Fields)
			if getErr != nil {
				return nil, getErr
			}
		}
		return markers, nil
	})
	if err != nil {
		return nil, err
	}
	visible := map[string]bool{}
	for _, row := range shown {
		visible[row.ID] = true
	}
	return visible, nil
}

func (s *Store) clearHiddenPendingSync(ctx context.Context, tx *docstore.Tx, owner string, pending []rules.Row, visible map[string]bool, held **ticket) (bool, error) {
	changed := false
	now := s.clock.Now().UTC().Truncate(time.Microsecond)
	for _, row := range pending {
		if visible[row.ID] || row.Fields.Locked() {
			continue
		}
		ref, err := itemRef(owner, row.ID)
		if err != nil {
			return false, err
		}
		if *held == nil {
			t := s.beginTicket(ctx, owner)
			*held = &t
		}
		if err := tx.Update(ref, map[string]any{rules.FieldSyncRequested: false, rules.FieldUpdatedAt: now}); err != nil {
			return false, err
		}
		changed = true
	}
	return changed, nil
}
