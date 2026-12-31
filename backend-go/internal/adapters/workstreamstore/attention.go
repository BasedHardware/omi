package workstreamstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"path"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

const attentionCollection = "processing_attention_items"

// DismissAttention atomically checks and dismisses an owner-owned ledger item.
func (s *Store) DismissAttention(ctx context.Context, call apix.Call, id string) error {
	owner := call.Tenant()
	ref, err := docstore.Doc("users", owner, attentionCollection, id)
	if errors.Is(err, docstore.ErrPath) {
		return workstreams.ErrAttentionMissing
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
		if !exists || len(row) == 0 {
			return workstreams.ErrAttentionMissing
		}
		cid, ok := row["conversation_id"].(string)
		if !ok || !docstore.StorableID(cid) {
			return workstreams.ErrAttentionMissing
		}
		source, err := docstore.Doc("users", owner, "conversations", cid)
		if err != nil {
			return err
		}
		var linked struct {
			ID any `firestore:"id"`
		}
		if _, getErr := tx.Get(source, &linked); getErr != nil {
			return errors.Join(workstreams.ErrAttentionVisibility, getErr)
		}
		deleted, err := attentionDeleted(tx, owner, cid, linked.ID)
		if err != nil {
			return err
		}
		if deleted {
			return workstreams.ErrAttentionMissing
		}
		return tx.Update(ref, map[string]any{"active": false, "dismissed": true})
	})
}

// The marker may be keyed by the physical document or its legacy stored ID.
func attentionDeleted(tx *docstore.Tx, owner, id string, stored any) (bool, error) {
	ids := []string{id}
	if alias, ok := stored.(string); ok && alias != id && docstore.StorableID(alias) {
		ids = append(ids, alias)
	}
	for _, key := range ids {
		ref, err := docstore.Doc("users", owner, "deleted_conversations", key)
		if err != nil {
			return false, err
		}
		var marker map[string]any
		if found, err := tx.Get(ref, &marker); err != nil || found {
			if err != nil {
				return false, errors.Join(workstreams.ErrAttentionVisibility, err)
			}
			return true, nil
		}
	}
	return false, nil
}

// AttentionConfig controls reconciliation and the Home presentation cutoff.
type AttentionConfig struct {
	ExpireNonRetryable bool
	AgeCutoff          time.Duration
}

// WithAttention sets the attention settings before the adapter is mounted.
func (s *Store) WithAttention(config AttentionConfig) *Store {
	s.attention = config
	return s
}

type attentionRow struct {
	workstreams.AttentionItem
	Generation string `json:"generation"`
}

type retryClaim struct {
	State          string    `firestore:"state"`
	OperationID    *string   `firestore:"operation_id"`
	CreatedAt      time.Time `firestore:"created_at"`
	CompletedAt    time.Time `firestore:"completed_at"`
	LeaseExpiresAt time.Time `firestore:"lease_expires_at"`
}

type attentionConversation struct {
	ID           any     `firestore:"id"`
	Recording    bool    `firestore:"recording"`
	Finalization string  `firestore:"finalization_status"`
	Early        bool    `firestore:"pre_pairing_quarantined"`
	HomeHidden   string  `firestore:"home_hidden_reason"`
	Deleted      bool    `firestore:"deleted"`
	IsDeleted    bool    `firestore:"is_deleted"`
	UserTitle    *string `firestore:"user_title"`
	Structured   struct {
		Title    *string `firestore:"title"`
		Overview string  `firestore:"overview"`
	} `firestore:"structured"`
}

// ListAttention rechecks the conversation and Python retry claim before reconciling each row.
func (s *Store) ListAttention(ctx context.Context, call apix.Call, checkMarkers bool, limit int) ([]workstreams.AttentionItem, error) {
	owner := call.Tenant()
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return nil, err
	}
	now := s.clock.Now().UTC().Truncate(time.Microsecond)
	var previous string
	result := []workstreams.AttentionItem{}
	for scanned := 0; limit == 0 || scanned < limit; {
		window := 500
		if limit > 0 {
			window = min(window, limit-scanned)
		}
		items, cursor, scannedPage, err := s.attentionPage(ctx, call, parent, previous, window, now)
		if err != nil {
			return nil, err
		}
		result = append(result, items...)
		scanned += scannedPage
		if scannedPage < window {
			break
		}
		previous = cursor
	}
	if !checkMarkers || len(result) == 0 {
		return result, nil
	}
	return s.filterAttentionMarkers(ctx, call, result)
}

func (s *Store) filterAttentionMarkers(ctx context.Context, call apix.Call, result []workstreams.AttentionItem) ([]workstreams.AttentionItem, error) {
	// Reconciliation precedes visibility. Only the client page filters markers,
	// not the set used by mark-all-seen.
	visible := make([]workstreams.AttentionItem, 0, len(result))
	budget, cancel := context.WithTimeout(ctx, 4*time.Second)
	defer cancel()
	for batch := range slices.Chunk(result, 50) {
		var ids []string
		for _, item := range batch {
			ids = append(ids, item.ConversationID, item.StoredID)
		}
		var deleted docstore.DeletedSet
		err := s.docs.ReadTenant(budget, call, func(tx docstore.TenantReadTx) error {
			var e error
			deleted, e = tx.DeletedConversations(ids)
			return e
		})
		if errors.Is(err, docstore.ErrDeletionsUnread) || errors.Is(err, context.DeadlineExceeded) {
			return visible, workstreams.ErrAttentionVisibility
		}
		if err != nil {
			return nil, err
		}
		for _, item := range batch {
			if !deleted[item.ConversationID] && !deleted[item.StoredID] {
				visible = append(visible, item)
			}
		}
	}
	return visible, nil
}

type attentionUpdate struct {
	ref    docstore.Ref
	fields map[string]any
}

func (s *Store) attentionPage(ctx context.Context, call apix.Call, parent docstore.Ref, after string, limit int, now time.Time) ([]workstreams.AttentionItem, string, int, error) {
	var items []workstreams.AttentionItem
	var cursor string
	var scanned int
	owner := call.Tenant()
	err := s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		rows, err := tx.ScanChildren(parent, docstore.GroupScan{
			Collection: attentionCollection, Filters: []docstore.Filter{{Field: "active", Operator: "==", Value: true}},
			FullDocument: true, Limit: limit, AfterPath: after,
		})
		if err != nil {
			return err
		}
		scanned = len(rows)
		if scanned > 0 {
			cursor = rows[scanned-1].Path
		}
		items, err = s.projectAttentionRows(tx, owner, rows, now)
		return err
	})
	return items, cursor, scanned, err
}

func (s *Store) projectAttentionRows(tx *docstore.Tx, owner string, rows []docstore.ScanRow, now time.Time) ([]workstreams.AttentionItem, error) {
	var items []workstreams.AttentionItem
	var updates []attentionUpdate
	for _, row := range rows {
		item, changes, err := s.projectAttention(tx, owner, row.Fields, now)
		if err != nil {
			return nil, err
		}
		if item != nil {
			items = append(items, *item)
		}
		if changes != nil {
			ref, err := docstore.Doc("users", owner, attentionCollection, path.Base(row.Path))
			if err != nil {
				return nil, err
			}
			updates = append(updates, attentionUpdate{ref: ref, fields: changes})
		}
	}
	for _, update := range updates {
		if err := tx.Update(update.ref, update.fields); err != nil {
			return nil, err
		}
	}
	return items, nil
}

func (s *Store) projectAttention(tx *docstore.Tx, owner string, fields map[string]any, now time.Time) (*workstreams.AttentionItem, map[string]any, error) {
	raw, err := json.Marshal(fields)
	if err != nil {
		return nil, nil, err
	}
	var row attentionRow
	if decodeErr := json.Unmarshal(raw, &row); decodeErr != nil {
		return nil, nil, decodeErr
	}
	if row.Failure == "v3_size_quarantine" {
		return quarantineAttention(tx, owner, row.AttentionItem, now)
	}
	conversation, resolved, err := readAttentionConversation(tx, owner, row.ConversationID)
	if err != nil {
		return nil, nil, err
	}
	// A hidden early recording keeps its item, so it is listed again if Support opens the recording.
	if playback.Quarantined(playback.Doc{"pre_pairing_quarantined": conversation.Early, "home_hidden_reason": conversation.HomeHidden}) {
		return nil, nil, nil
	}
	if resolved {
		return nil, map[string]any{"active": false, "resolved_at": now}, nil
	}
	claim, err := readAttentionClaim(tx, owner, row.ConversationID, row.Generation)
	if err != nil {
		return nil, nil, err
	}
	row.Title = conversation.UserTitle
	if row.Title == nil || *row.Title == "" {
		row.Title = conversation.Structured.Title
	}
	item, changes := s.applyAttentionState(row, claim, now)
	if item != nil {
		if storedID, ok := conversation.ID.(string); ok {
			item.StoredID = storedID
		}
	}
	return item, changes, nil
}

// Quarantined recordings supply timing and the pending obligation only.
func quarantineAttention(tx *docstore.Tx, owner string, item workstreams.AttentionItem, now time.Time) (*workstreams.AttentionItem, map[string]any, error) {
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return nil, nil, err
	}
	if _, err = docstore.Doc("users", owner, "conversations", item.ConversationID); err != nil {
		return nil, nil, err
	}
	docs, err := tx.ScanChildren(parent, docstore.GroupScan{Collection: "conversations", Limit: 1,
		StartPath: "users/" + owner + "/conversations/" + item.ConversationID,
		Fields:    []string{"id", "v3_pending", "deleted", "is_deleted", "started_at", "finished_at", "created_at", "pre_pairing_quarantined", "home_hidden_reason"}})
	if err != nil {
		return nil, nil, err
	}
	var source map[string]any
	if len(docs) > 0 && path.Base(docs[0].Path) == item.ConversationID {
		source = docs[0].Fields
	}
	if playback.Quarantined(source) {
		return nil, nil, nil
	}
	if !pyvalue.Truthy(source["v3_pending"]) || pyvalue.Truthy(source["deleted"]) || pyvalue.Truthy(source["is_deleted"]) {
		return nil, map[string]any{"active": false, "resolved_at": now}, nil
	}
	if storedID, ok := source["id"].(string); ok {
		item.StoredID = storedID
	}
	item.Title, item.StartedAt, item.Duration = nil, nil, 0
	start, ok := source["started_at"].(time.Time)
	if !ok {
		start, ok = source["created_at"].(time.Time)
	}
	if ok {
		item.StartedAt = &start
		if end, ok := source["finished_at"].(time.Time); ok {
			item.Duration = max(0, end.Sub(start).Seconds())
		}
	}
	return &item, nil, nil
}

func readAttentionConversation(tx *docstore.Tx, owner, id string) (attentionConversation, bool, error) {
	ref, err := docstore.Doc("users", owner, "conversations", id)
	if err != nil {
		return attentionConversation{}, false, err
	}
	var row attentionConversation
	found, err := tx.Get(ref, &row)
	return row, !found || row.Deleted || row.IsDeleted || row.Structured.Overview != "" || row.Recording && row.Finalization == "completed", err
}

func readAttentionClaim(tx *docstore.Tx, owner, id, generation string) (retryClaim, error) {
	hash := sha256.Sum256([]byte(id + ":" + generation))
	ref, err := docstore.Doc("users", owner, "conversations", id, "processing_retry_claims", hex.EncodeToString(hash[:]))
	if err != nil {
		return retryClaim{}, err
	}
	var claim retryClaim
	_, err = tx.Get(ref, &claim)
	return claim, err
}

func (s *Store) applyAttentionState(row attentionRow, claim retryClaim, now time.Time) (*workstreams.AttentionItem, map[string]any) {
	failedRetry := claim.State == "failed" && row.Retry.State == "failed"
	if failedRetry {
		row.Retryable = true
	}
	if claim.State != "" {
		row.Retry = workstreams.AttentionRetry{State: claim.State, OperationID: claim.OperationID}
	}
	if s.attention.ExpireNonRetryable && row.Failure == "recovery_structure_unavailable" && !row.Retryable &&
		row.Retry.State != "in_progress" && !row.CreatedAt.IsZero() && !row.CreatedAt.After(now.Add(-7*24*time.Hour)) {
		return nil, map[string]any{"active": false, "expired_at": now, "expiry_reason": "non_retryable_ttl"}
	}
	// Python counts aged failures for telemetry but still returns them.
	return &row.AttentionItem, nil
}

// MarkAttentionSeen updates existing owner rows, including inactive explicit selections.
func (s *Store) MarkAttentionSeen(ctx context.Context, call apix.Call, selection workstreams.SeenSelection) error {
	ids := selection.IDs
	if selection.All {
		items, err := s.ListAttention(ctx, call, false, 0)
		if err != nil {
			return err
		}
		ids = make([]string, 0, len(items))
		for _, item := range items {
			ids = append(ids, item.ID)
		}
	}
	for _, id := range ids {
		if err := s.markAttentionSeen(ctx, call, id); err != nil {
			return err
		}
	}
	return nil
}

func (s *Store) markAttentionSeen(ctx context.Context, call apix.Call, id string) error {
	owner := call.Tenant()
	ref, err := docstore.Doc("users", owner, attentionCollection, id)
	if err != nil {
		return err
	}
	return s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		var row map[string]any
		found, err := tx.Get(ref, &row)
		if err != nil || !found {
			return err
		}
		return tx.Update(ref, map[string]any{"seen": true})
	})
}
