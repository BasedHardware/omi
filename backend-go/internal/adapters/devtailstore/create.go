package devtailstore

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"

	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Receipts store references only. Re-read the current rows under the owner
// fence so a retry cannot return deleted or subsequently locked content.
type createReceipt struct {
	Digest    string
	Operation string
	IDs       []string
	Done      bool
}

func createRef(c apix.Call, w devtail.Change) (docstore.Ref, createReceipt, error) {
	body, err := json.Marshal([]any{w.Resource, w.Batch, w.Rows})
	if err != nil {
		return docstore.Ref{}, createReceipt{}, err
	}
	digest := fmt.Sprintf("%x", sha256.Sum256(body))
	op := c.Operation("create-" + c.Principal().RateKey)
	key := op
	if !w.Keyed {
		// Only coalesce identical unkeyed writes while effects are pending.
		key = fmt.Sprintf("%x", sha256.Sum256([]byte(c.Principal().RateKey+":"+digest)))
	}
	ref, err := rowRef(c.Tenant(), "dev_create_receipts", key)
	return ref, createReceipt{Digest: digest, Operation: op}, err
}

func (s *Store) commitCreate(ctx context.Context, c apix.Call, w devtail.Change) ([]doc, error) {
	if len(w.Rows) == 0 {
		return []doc{}, s.check(ctx, c, w.Resource == "memories", true)
	}
	ref, initial, err := createRef(c, w)
	if err != nil {
		return nil, err
	}
	memory := w.Resource == "memories"
	var receipt createReceipt
	var prepared, rows []doc
	principal := c.Principal()
	// Check for replay before category inference, then check again in the
	// insert transaction in case another request committed during inference.
	apply := func(tx *docstore.Tx) error {
		var e error
		receipt, rows, e = initial.apply(tx, ref, principal, w.Resource, prepared)
		return e
	}
	if err = s.Docs.FencedRead(ctx, c, principal.Tenant, apply); err != nil {
		return nil, err
	}
	if rows == nil {
		prepared, err = s.prepare(ctx, c, w, memory)
		if err != nil {
			return nil, err
		}
		if err = s.Docs.Fenced(ctx, c, principal.Tenant, apply); err != nil {
			return nil, err
		}
	}
	if receipt.Done {
		return rows, nil
	}
	if err = s.afterCreate(ctx, c, rows, memory, receipt.Operation); err != nil {
		return nil, err
	}
	err = s.Docs.Fenced(ctx, c, principal.Tenant, func(tx *docstore.Tx) error {
		var current createReceipt
		if _, e := tx.Get(ref, &current); e != nil {
			return e
		}
		if current.Operation != receipt.Operation {
			return nil
		}
		if !w.Keyed {
			return tx.Delete(ref)
		}
		current.Done = true
		return tx.Set(ref, current)
	})
	return rows, err
}

func replayRows(tx *docstore.Tx, uid, resource, digest string, r createReceipt) ([]doc, error) {
	if r.Digest != digest || len(r.IDs) == 0 {
		return nil, devtail.Refuse(409, "Idempotency key already used")
	}
	rows := make([]doc, 0, len(r.IDs))
	for _, id := range r.IDs {
		ref, err := rowRef(uid, resource, id)
		if err != nil {
			return nil, err
		}
		var row doc
		found, err := tx.Get(ref, &row)
		if err != nil {
			return nil, err
		}
		if !found || row["deleted"] == true || row["is_locked"] == true || resource == "memories" && !eligible(row) {
			return nil, devtail.Refuse(409, "Created row no longer available")
		}
		rows = append(rows, row)
	}
	return rows, nil
}

func (r createReceipt) apply(tx *docstore.Tx, ref docstore.Ref, p apix.Principal, resource string, prepared []doc) (createReceipt, []doc, error) {
	if resource == "memories" {
		if err := authorize(tx, p, true); err != nil {
			return r, nil, err
		}
	}
	var prior createReceipt
	found, err := tx.Get(ref, &prior)
	if err != nil {
		return r, nil, err
	}
	if found {
		rows, e := replayRows(tx, p.Tenant, resource, r.Digest, prior)
		return prior, rows, e
	}
	if prepared == nil {
		return r, nil, nil
	}
	for _, row := range prepared {
		r.IDs = append(r.IDs, text(row["id"]))
	}
	if err = insert(tx, p.Tenant, resource, prepared); err != nil {
		return r, nil, err
	}
	return r, prepared, tx.Create(ref, r)
}
