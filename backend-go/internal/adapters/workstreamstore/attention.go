package workstreamstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"path"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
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
		if !exists {
			return workstreams.ErrAttentionMissing
		}
		return tx.Update(ref, map[string]any{"active": false, "dismissed": true})
	})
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
	Active     bool   `firestore:"active"`
	Generation string `firestore:"generation"`
}

type retryClaim struct {
	State          string    `firestore:"state"`
	OperationID    *string   `firestore:"operation_id"`
	CreatedAt      time.Time `firestore:"created_at"`
	CompletedAt    time.Time `firestore:"completed_at"`
	LeaseExpiresAt time.Time `firestore:"lease_expires_at"`
}

type attentionConversation struct {
	Deleted    bool    `firestore:"deleted"`
	IsDeleted  bool    `firestore:"is_deleted"`
	UserTitle  *string `firestore:"user_title"`
	Structured struct {
		Title    *string `firestore:"title"`
		Overview string  `firestore:"overview"`
	} `firestore:"structured"`
}

// ListAttention rechecks the conversation and Python retry claim before reconciling each row.
func (s *Store) ListAttention(ctx context.Context, call apix.Call, hideAged bool, limit int) ([]workstreams.AttentionItem, error) {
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
		rows, err := s.attentionCandidates(ctx, call, parent, previous, window)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			id := path.Base(row.Path)
			item, visible, err := s.reconcileAttention(ctx, call, id, now, hideAged)
			if err != nil {
				return nil, err
			}
			if visible {
				result = append(result, item)
			}
			scanned++
		}
		if len(rows) < window {
			break
		}
		previous = rows[len(rows)-1].Path
	}
	return result, nil
}

func (s *Store) attentionCandidates(ctx context.Context, call apix.Call, parent docstore.Ref, after string, limit int) ([]docstore.ScanRow, error) {
	var rows []docstore.ScanRow
	err := s.docs.FencedRead(ctx, call, call.Tenant(), func(tx *docstore.Tx) error {
		var err error
		rows, err = tx.ScanChildren(parent, docstore.GroupScan{
			Collection: attentionCollection, Filters: []docstore.Filter{{Field: "active", Operator: "==", Value: true}},
			Fields: []string{"active"}, Limit: limit, AfterPath: after,
		})
		return err
	})
	return rows, err
}

func (s *Store) reconcileAttention(ctx context.Context, call apix.Call, id string, now time.Time, hideAged bool) (workstreams.AttentionItem, bool, error) {
	owner := call.Tenant()
	ref, err := docstore.Doc("users", owner, attentionCollection, id)
	if err != nil {
		return workstreams.AttentionItem{}, false, err
	}
	var row attentionRow
	var visible bool
	err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		row = attentionRow{}
		visible = false
		found, readErr := tx.Get(ref, &row)
		if readErr != nil || !found || !row.Active {
			return readErr
		}
		conversation, resolved, readErr := readAttentionConversation(tx, owner, row.ConversationID)
		if readErr != nil {
			return readErr
		}
		if resolved {
			return tx.Update(ref, map[string]any{"active": false, "resolved_at": now})
		}
		claim, readErr := readAttentionClaim(tx, owner, row.ConversationID, row.Generation)
		if readErr != nil {
			return readErr
		}
		row.Title = conversation.UserTitle
		if row.Title == nil || *row.Title == "" {
			row.Title = conversation.Structured.Title
		}
		visible, readErr = s.applyAttentionState(tx, ref, &row, claim, now, hideAged)
		return readErr
	})
	return row.AttentionItem, visible, err
}

func readAttentionConversation(tx *docstore.Tx, owner, id string) (attentionConversation, bool, error) {
	ref, err := docstore.Doc("users", owner, "conversations", id)
	if err != nil {
		return attentionConversation{}, false, err
	}
	var row attentionConversation
	found, err := tx.Get(ref, &row)
	return row, !found || row.Deleted || row.IsDeleted || row.Structured.Overview != "", err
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

func (s *Store) applyAttentionState(tx *docstore.Tx, ref docstore.Ref, row *attentionRow, claim retryClaim, now time.Time, hideAged bool) (bool, error) {
	failedRetry := claim.State == "failed" && row.Retry.State == "failed"
	if failedRetry {
		row.Retryable = true
	}
	if claim.State != "" {
		row.Retry = workstreams.AttentionRetry{State: claim.State, OperationID: claim.OperationID}
	}
	if s.attention.ExpireNonRetryable && row.Failure == "recovery_structure_unavailable" && !row.Retryable &&
		row.Retry.State != "in_progress" && !row.CreatedAt.IsZero() && !row.CreatedAt.After(now.Add(-7*24*time.Hour)) {
		return false, tx.Update(ref, map[string]any{"active": false, "expired_at": now, "expiry_reason": "non_retryable_ttl"})
	}
	return !hideAged || !attentionAged(row.AttentionItem, claim, now, s.attention.AgeCutoff), nil
}

func attentionAged(item workstreams.AttentionItem, claim retryClaim, now time.Time, cutoff time.Duration) bool {
	if cutoff <= 0 {
		return false
	}
	if item.Retry.State == "in_progress" {
		expires := claim.LeaseExpiresAt
		if expires.IsZero() && !claim.CreatedAt.IsZero() {
			expires = claim.CreatedAt.Add(30 * time.Minute)
		}
		if claim.State == "" || expires.After(now) {
			return false
		}
	}
	latest := item.CreatedAt
	for _, value := range []time.Time{claim.CreatedAt, claim.CompletedAt} {
		if value.After(latest) {
			latest = value
		}
	}
	return !latest.IsZero() && latest.Before(now.Add(-cutoff))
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
