package devtailstore

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const pendingCreateWindow = 5 * time.Minute

// Receipts store references only. Re-read the current rows under the owner
// fence so a retry cannot return deleted or subsequently locked content.
type createReceipt struct {
	Digest    string
	Operation string
	IDs       []string
	Done      bool
	CreatedAt time.Time `firestore:"created_at"`
}

func createIdentity(c apix.Call, w devtail.Change) (string, createReceipt, error) {
	body, err := json.Marshal([]any{w.Resource, w.Batch, w.Rows})
	if err != nil {
		return "", createReceipt{}, err
	}
	digest := fmt.Sprintf("%x", sha256.Sum256(body))
	scope := c.Principal().RateKey
	op := c.Operation("create-" + scope)
	key := op
	if !w.Keyed {
		// Only coalesce identical unkeyed writes while effects are pending.
		key = fmt.Sprintf("%x", sha256.Sum256([]byte(scope+":"+digest)))
	}
	return key, createReceipt{Digest: digest, Operation: op}, nil
}

func (s *Store) commitCreate(ctx context.Context, c apix.Call, w devtail.Change) ([]doc, error) {
	if len(w.Rows) == 0 {
		return []doc{}, s.check(ctx, c, w.Resource == "memories", true)
	}
	key, baseReceipt, err := createIdentity(c, w)
	if err != nil {
		return nil, err
	}
	var ref docstore.Ref
	memory := w.Resource == "memories"
	var receipt createReceipt
	var prepared, rows []doc
	principal := c.Principal()
	// Check for replay before category inference, then check again in the
	// insert transaction in case another request committed during inference.
	apply := func(tx *docstore.Tx) error {
		var generation int64
		var e error
		initial, id := baseReceipt, key
		if w.Resource == "action_items" {
			generation, e = taskGeneration(tx, principal.Tenant)
			if e != nil {
				return e
			}
			suffix := fmt.Sprintf("-g%d", generation)
			id += suffix
			initial.Operation += suffix
		}
		ref, e = rowRef(principal.Tenant, "dev_create_receipts", id)
		if e != nil {
			return e
		}
		initial.CreatedAt = s.Clock.Now().UTC()
		receipt, rows, e = initial.apply(tx, ref, principal, w, generation, prepared)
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
	return rows, s.finishCreate(ctx, c, ref, receipt.Operation, w.Keyed)
}

func (s *Store) finishCreate(ctx context.Context, c apix.Call, ref docstore.Ref, operation string, keyed bool) error {
	return s.Docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		var current createReceipt
		if _, e := tx.Get(ref, &current); e != nil {
			return e
		}
		if current.Operation != operation {
			return nil
		}
		if !keyed {
			return tx.Delete(ref)
		}
		current.Done = true
		return tx.Set(ref, current)
	})
}

func replayRows(tx *docstore.Tx, uid, resource, digest string, generation int64, r createReceipt) ([]doc, error) {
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
		retired := resource == "action_items" && row["account_generation"] != generation
		if !found || retired || row["deleted"] == true || row["is_locked"] == true || resource == "memories" && !eligible(row) {
			return nil, devtail.Refuse(409, "Created row no longer available")
		}
		rows = append(rows, row)
	}
	return rows, nil
}

func (r createReceipt) apply(tx *docstore.Tx, ref docstore.Ref, p apix.Principal, w devtail.Change, generation int64, prepared []doc) (createReceipt, []doc, error) {
	if w.Resource == "memories" {
		if err := authorize(tx, p, true); err != nil {
			return r, nil, err
		}
	}
	var prior createReceipt
	found, err := tx.Get(ref, &prior)
	if err != nil {
		return r, nil, err
	}
	if found && (w.Keyed || r.CreatedAt.Before(prior.CreatedAt.Add(pendingCreateWindow))) {
		rows, e := replayRows(tx, p.Tenant, w.Resource, r.Digest, generation, prior)
		return prior, rows, e
	}
	if prepared == nil {
		return r, nil, nil
	}
	for _, row := range prepared {
		r.IDs = append(r.IDs, text(row["id"]))
	}
	if err = insert(tx, p.Tenant, w.Resource, generation, prepared); err != nil {
		return r, nil, err
	}
	// The transaction read above guards replacement of an expired receipt.
	return r, prepared, tx.Set(ref, r)
}
