// Package integrations sends finalized-conversation webhooks and stores their receipts.
package integrations

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/integrationfanout"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Receipts stores each delivery disposition in the owner's Firestore subtree.
type Receipts struct {
	Store *docstore.Store
}

// ConversationDeleted checks just the claimed row and its marker. Merge
// selection, folded custody and short-clip policy belong to the claim.
func (s Receipts) ConversationDeleted(ctx context.Context, g queue.Guarded, id string) (bool, error) {
	var deleted bool
	err := s.Store.ReadTenant(ctx, g, func(tx docstore.TenantReadTx) error {
		pair, err := tx.GetPaths([]string{"conversations", id}, []string{docstore.ConversationTombstones, id})
		if err != nil {
			return err
		}
		deleted = !pair[0].Exists || pair[1].Exists || docstore.ConversationDeletionFlag(pair[0].Fields) || playback.Withdrawn(pair[0].Fields)
		return nil
	})
	if err == nil || errors.Is(err, queue.ErrLease) || errors.Is(err, context.Canceled) {
		return deleted, err
	}
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return false, storeError(err)
	}
	return false, queue.Classify(errors.New("integration: conversation reread failed"), queue.Retry(integrationfanout.CauseStore, 0))
}

type storedReceipt struct {
	Suppressed bool                       `firestore:"suppressed,omitempty"`
	Delivered  bool                       `firestore:"delivered"`
	Pending    *integrationfanout.Attempt `firestore:"pending,omitempty"`
}

// Read returns the terminal dispositions for a batch and checks the owner fence.
func (s Receipts) Read(ctx context.Context, g queue.Guarded, event integrationfanout.Event, ids []integrationfanout.Receipt) (map[integrationfanout.Receipt]integrationfanout.Settlement, error) {
	owner := g.Tenant()
	var dispositions map[integrationfanout.Receipt]integrationfanout.Settlement
	err := s.Store.Fenced(ctx, g, g.Tenant(), func(tx *docstore.Tx) error {
		pending, readErr := pendingIDs(tx, owner, event)
		if readErr != nil {
			return readErr
		}
		dispositions, readErr = readReceipts(tx, owner, append(pending, ids...))
		return readErr
	})
	return dispositions, storeError(err)
}

// Destination settings can disappear between settlement and bookkeeping.
// Discover only this revision's pending keys, then verify the typed receipts
// against their canonical paths in the same owner-fenced transaction.
func pendingIDs(tx *docstore.Tx, owner string, event integrationfanout.Event) ([]integrationfanout.Receipt, error) {
	if event.ConversationID == "" {
		return nil, nil
	}
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return nil, err
	}
	scan := docstore.GroupScan{Collection: "integration_delivery_receipts", Fields: []string{"pending.AppID"}, Limit: 100,
		Filters: []docstore.Filter{
			{Field: "pending.ConversationID", Operator: "==", Value: event.ConversationID},
			{Field: "pending.Revision", Operator: "==", Value: event.Revision},
		}}
	var ids []integrationfanout.Receipt
	for {
		rows, err := tx.ScanChildren(parent, scan)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			pending, ok := row.Fields["pending"].(map[string]any)
			if !ok {
				return nil, docstore.ErrOwnerMismatch
			}
			app, ok := pending["AppID"].(string)
			id := integrationfanout.Receipt{ConversationID: event.ConversationID, Revision: event.Revision, AppID: app}
			if !ok || row.Path != "users/"+owner+"/"+scan.Collection+"/"+receiptKey(id) {
				return nil, docstore.ErrOwnerMismatch
			}
			ids = append(ids, id)
		}
		if len(rows) < scan.Limit {
			return ids, nil
		}
		scan.AfterPath = rows[len(rows)-1].Path
	}
}

func readReceipts(tx *docstore.Tx, owner string, ids []integrationfanout.Receipt) (map[integrationfanout.Receipt]integrationfanout.Settlement, error) {
	dispositions := make(map[integrationfanout.Receipt]integrationfanout.Settlement)
	for _, id := range ids {
		if _, seen := dispositions[id]; seen {
			continue
		}
		ref, err := receiptRef(owner, id)
		if err != nil {
			return nil, err
		}
		var receipt storedReceipt
		found, err := tx.Get(ref, &receipt)
		if err != nil {
			return nil, err
		}
		if found {
			disposition := integrationfanout.Rejected
			if receipt.Suppressed {
				disposition = integrationfanout.Suppressed
			} else if receipt.Delivered {
				disposition = integrationfanout.Accepted
			}
			if a := receipt.Pending; a != nil && (a.Receipt != id || a.Disposition != disposition) {
				return nil, docstore.ErrOwnerMismatch
			}
			dispositions[id] = integrationfanout.Settlement{Disposition: disposition, Pending: receipt.Pending}
		}
	}
	return dispositions, nil
}

// Record writes the first terminal disposition and preserves it on replay.
func (s Receipts) Record(ctx context.Context, g queue.Guarded, attempt integrationfanout.Attempt) error {
	id, disposition := attempt.Receipt, attempt.Disposition
	if disposition != integrationfanout.Accepted && disposition != integrationfanout.Rejected && disposition != integrationfanout.Suppressed {
		return queue.Classify(errors.New("integration: nonterminal receipt"), queue.Fail(integrationfanout.CauseInvalid))
	}
	ref, err := receiptRef(g.Tenant(), id)
	if err != nil {
		return storeError(err)
	}
	err = s.Store.Fenced(ctx, g, g.Tenant(), func(tx *docstore.Tx) error {
		var previous storedReceipt
		found, getErr := tx.Get(ref, &previous)
		if getErr != nil || found {
			return getErr
		}
		if disposition == integrationfanout.Suppressed {
			return tx.Create(ref, storedReceipt{Suppressed: true})
		}
		return tx.Create(ref, storedReceipt{Delivered: disposition == integrationfanout.Accepted, Pending: &attempt})
	})
	return storeError(err)
}

func receiptRef(owner string, id integrationfanout.Receipt) (docstore.Ref, error) {
	if id.ConversationID == "" || id.Revision <= 0 {
		return docstore.Ref{}, docstore.ErrPath
	}
	return docstore.Doc("users", owner, "integration_delivery_receipts", receiptKey(id))
}

func receiptKey(id integrationfanout.Receipt) string {
	hash := sha256.Sum256([]byte(strconv.Quote(id.ConversationID) + ":" + strconv.FormatInt(id.Revision, 10) + ":" + id.AppID))
	return hex.EncodeToString(hash[:])
}

func storeError(err error) error {
	switch {
	case err == nil:
		return nil
	case errors.Is(err, docstore.ErrOwnerDeleting):
		return queue.Classify(err, queue.Hold(integrationfanout.CauseDeleting, time.Minute))
	case errors.Is(err, docstore.ErrPath):
		return queue.Classify(err, queue.Fail(integrationfanout.CauseInvalid))
	case errors.Is(err, docstore.ErrExists), errors.Is(err, docstore.ErrOwnerMismatch):
		return queue.Classify(err, queue.Fail(integrationfanout.CauseStore))
	}
	if call, ok := errors.AsType[*docstore.CallError](err); ok && call.Kind == docstore.KindRejected {
		return queue.Classify(err, queue.Fail(integrationfanout.CauseStore))
	}
	return queue.Classify(err, queue.Retry(integrationfanout.CauseStore, 0))
}
