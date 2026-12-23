package sessionstore

import (
	"context"
	"crypto/sha256"
	"fmt"
	"math"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const handbackLease = "go_batch_handback_lease"

// The checked Sync operator parks and claims the epoch in a single write.
// Check both before sealing and when committing a page or reopening Python.
func handbackOwner(tx *docstore.Tx, hash string) (docstore.Ref, externalRow, error) {
	ref, err := docstore.Doc("batch_pipeline_prod_owners", hash)
	if err != nil {
		return ref, nil, err
	}
	var owner externalRow
	now, err := tx.GetReadTime(ref, &owner)
	if err != nil {
		return ref, nil, err
	}
	if raw, set := owner[handbackLease]; set {
		// A purge may have changed cancellations behind an interrupted cursor.
		// Only the checked operator can re-verify that entire imported prefix.
		if _, imported := owner[cursorField]; imported {
			return ref, nil, queue.ErrState
		}
		lease, mapped := raw.(externalRow)
		// Dedicated handbacks must never invoke the normal seal, including
		// after interruption before committing the first receipt page.
		if _, dedicated := lease["seal_only"]; dedicated {
			return ref, nil, queue.ErrState
		}
		token, isToken := lease["token"].(string)
		epoch, isEpoch := lease["epoch"].(int64)
		until, valid := lease["until"].(time.Time)
		if !mapped || !isToken || !isEpoch || token == "" || epoch <= 0 ||
			owner["batch_engine_epoch"] != epoch || owner["batch_engine"] != "to_python" ||
			!valid || now.IsZero() || now.Before(until) {
			return ref, nil, queue.ErrState
		}
	}
	return ref, owner, nil
}

type externalPage struct {
	epoch, generation int64
	after             string
	done              bool
}

// Handback advances at most one sealed page. Retry false with the same epoch,
// including after a restart. Only the empty page after a successful drain can
// reopen Python. SQL is never called inside a retryable Firestore transaction.
func (e ExternalOwners) Handback(ctx context.Context, live docstore.Live, epoch int64) (bool, error) {
	uid := live.Tenant()
	if !e.valid(uid) || e.Clock == nil || epoch <= 0 || epoch == math.MaxInt64 {
		return false, queue.ErrState
	}
	hash := fmt.Sprintf("%x", sha256.Sum256([]byte(uid)))
	var page externalPage
	err := e.Docs.Fenced(ctx, live, uid, func(tx *docstore.Tx) error {
		var err error
		page, err = parkExternal(tx, uid, hash, epoch)
		return err
	})
	if err != nil {
		return false, err
	}
	if page.done {
		return true, nil
	}
	drained, err := e.Sessions.SealEpoch(ctx, uid, epoch)
	if err != nil || !drained {
		return false, err
	}
	receipts, err := e.Sessions.SealedReceipts(ctx, uid, epoch, page.after)
	if err != nil {
		return false, err
	}
	expires := e.Clock.Now().Add(45 * 24 * time.Hour) // sync_content_documents.LEDGER_RETENTION_DAYS
	err = e.Docs.Fenced(ctx, live, uid, func(tx *docstore.Tx) error {
		return page.commit(tx, uid, hash, receipts, expires)
	})
	return len(receipts) == 0 && err == nil, err
}

func parkExternal(tx *docstore.Tx, uid, hash string, epoch int64) (externalPage, error) {
	page := externalPage{epoch: epoch}
	ref, owner, err := handbackOwner(tx, hash)
	if err != nil {
		return page, err
	}
	if _, set := owner[externalFlag]; !set && owner["batch_engine"] == "python" && owner["batch_engine_epoch"] == epoch+1 {
		page.done = true
		return page, nil
	}
	if owner[externalFlag] != true || owner["batch_engine_epoch"] != epoch {
		return page, queue.ErrState
	}
	_, page.generation, err = externalPrivacy(tx, uid, hash, false, true)
	if err != nil {
		return page, err
	}
	switch owner["batch_engine"] {
	case "to_python":
		if raw, set := owner[cursorField]; set {
			var ok bool
			page.after, ok = raw.(string)
			if !ok || !ValidKey(session.IdempotencyKey(page.after)) {
				return page, ErrReceiptConflict
			}
		}
		return page, nil
	case "go", "to_go":
		if err := externalRamp(tx, uid, true); err != nil {
			return page, err
		}
		return page, tx.Update(ref, externalRow{"batch_engine": "to_python", cursorField: docstore.DeleteField})
	default:
		return page, queue.ErrState
	}
}

func (p externalPage) commit(tx *docstore.Tx, uid, hash string, receipts []ExternalReceipt, expires time.Time) error {
	ref, owner, err := handbackOwner(tx, hash)
	if err != nil {
		return err
	}
	cursor, present := owner[cursorField]
	if owner["batch_engine"] != "to_python" || owner["batch_engine_epoch"] != p.epoch || owner[externalFlag] != true ||
		present != (p.after != "") || present && cursor != p.after {
		return queue.ErrState
	}
	_, generation, err := externalPrivacy(tx, uid, hash, false, true)
	if err != nil {
		return err
	}
	if generation != p.generation {
		return queue.ErrState
	}
	updates := externalRow{}
	if _, set := owner[handbackLease]; set {
		updates[handbackLease] = docstore.DeleteField
	}
	if len(receipts) == 0 {
		updates["batch_engine"], updates["batch_engine_epoch"] = "python", p.epoch+1
		updates[cursorField], updates[externalFlag] = docstore.DeleteField, docstore.DeleteField
		return tx.Update(ref, updates)
	}
	if err := p.project(tx, uid, receipts, expires); err != nil {
		return err
	}
	updates[cursorField] = receipts[len(receipts)-1].ContentID
	return tx.Update(ref, updates)
}

func (p externalPage) project(tx *docstore.Tx, uid string, receipts []ExternalReceipt, expires time.Time) error {
	parent, err := docstore.Doc("users", uid)
	if err != nil {
		return err
	}
	refs := make([]docstore.Ref, 0, len(receipts))
	after := p.after
	for _, r := range receipts {
		key, ok := strings.CutPrefix(r.Handle, "bp_go_")
		if !ok || !ValidKey(session.IdempotencyKey(key)) || !ValidKey(session.IdempotencyKey(r.ContentID)) || r.ContentID <= after {
			return ErrReceiptConflict
		}
		after = r.ContentID
		ref, refErr := docstore.Doc("users", uid, "sync_content_ledger", r.ContentID)
		if refErr != nil {
			return refErr
		}
		refs = append(refs, ref)
	}
	// Read only existing receipts. Create still guards each missing ID, and
	// the entire page and cursor commit together under the same fences.
	existing, err := tx.ExistingChildren(parent, "sync_content_ledger", refs)
	if err != nil {
		return err
	}
	for i, r := range receipts {
		status := "go_session_receipt"
		if r.Cancelled {
			status = "owner_cancelled"
		}
		if current, present := existing[refs[i]]; present {
			if current["engine"] != "go" || current["job_id"] != r.Handle || current["status"] != status ||
				current["engine_epoch"] != p.epoch {
				return ErrReceiptConflict
			}
			continue
		}
		if err := tx.Create(refs[i], externalRow{"engine": "go", "engine_epoch": p.epoch,
			"job_id": r.Handle, "status": status, "expires_at": expires}); err != nil {
			return err
		}
	}
	return nil
}
