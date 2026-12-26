package actionitemstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// commit runs one fenced write transaction under the three brackets every write of this
// collection carries, in this order: the effects job is recorded, the writer ticket is
// taken, the transaction runs, the ticket is released (whatever happened), the list version
// is bumped when a document changed, and the effects job is activated (or, when this request
// recorded it and nothing changed, removed).
//
// apply must be safe to repeat: Firestore reruns it when the transaction is retried. It
// reports whether it staged any document change.
func (s *Store) commit(ctx context.Context, call apix.Call, plan effectsPlan, apply func(tx *docstore.Tx) (changed bool, err error)) error {
	owner := call.Tenant()
	admitted, err := s.admitEffects(ctx, call, plan)
	if err != nil {
		return err
	}
	held := s.beginTicket(ctx, owner)
	var changed bool
	err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		var applyErr error
		changed, applyErr = apply(tx)
		return applyErr
	})
	s.finishTicket(ctx, owner, held)
	if err != nil {
		return classifyWrite(err)
	}
	if changed {
		s.bumpListVersion(ctx, owner)
	}
	refreshDescription := plan.mutation == rules.MutationUpdate && len(plan.vectorIDs) > 0
	return s.settleEffects(ctx, owner, admitted, changed || refreshDescription)
}

// CreateOrder is the unit's create request.
type CreateOrder = actionitems.CreateOrder

// Created is the unit's create outcome.
type Created = actionitems.Created

// Decide is the unit's in-transaction decision about one row.
type Decide = actionitems.Decide

// Screen is the unit's in-transaction decision about rows to delete.
type Screen = actionitems.Screen

// Create writes new rows in one transaction: all of them or none. The transaction reads
// the account generation it stamps, so a row can never carry a stale one.
func (s *Store) Create(ctx context.Context, call apix.Call, order CreateOrder) (Created, error) {
	owner := call.Tenant()
	ids := make([]string, order.Count)
	for i := range ids {
		id, err := s.cfg.NewID()
		if err != nil {
			return Created{}, err
		}
		ids[i] = id
	}
	var created Created
	plan := effectsPlan{mutation: order.Mutation, ids: ids, deduplicate: order.IdempotencyKey != ""}
	err := s.commit(ctx, call, plan, func(tx *docstore.Tx) (bool, error) {
		generation, err := accountGeneration(tx, owner)
		if err != nil {
			return false, err
		}
		if order.IdempotencyKey != "" {
			existing, found, findErr := findByIdempotencyKey(tx, owner, order.IdempotencyKey, generation)
			if findErr != nil {
				return false, findErr
			}
			if found {
				created = Created{Rows: []rules.Row{existing}, Reused: true}
				return false, nil
			}
		}
		if sourceErr := s.checkSources(tx, owner, order.Sources); sourceErr != nil {
			return false, sourceErr
		}
		documents := order.Build(rules.Stamp{Now: order.Now, IdempotencyKey: order.IdempotencyKey, AccountGeneration: generation})
		rows, err := stage(tx, owner, ids, documents)
		created = Created{Rows: rows}
		return len(rows) > 0, err
	})
	if err != nil || !created.Reused {
		return created, err
	}
	// Reuse the original item's job key. An imported or pre-port item may have
	// no job; a normal retry leaves the original vector operation in custody.
	plan.ids = []string{created.Rows[0].ID}
	admitted, err := s.admitEffects(ctx, call, plan)
	if err != nil {
		return created, err
	}
	return created, s.settleEffects(ctx, owner, admitted, true)
}

// stage sets one new document per id and returns the rows as written.
func stage(tx *docstore.Tx, owner string, ids []string, documents []rules.Fields) ([]rules.Row, error) {
	rows := make([]rules.Row, 0, len(documents))
	for i, fields := range documents {
		ref, err := itemRef(owner, ids[i])
		if err != nil {
			return nil, err
		}
		if setErr := tx.Set(ref, map[string]any(fields)); setErr != nil {
			return nil, setErr
		}
		rows = append(rows, rules.Row{ID: ids[i], Fields: fields})
	}
	return rows, nil
}

// accountGeneration reads the owner's current account generation; a missing control
// document is generation zero.
func accountGeneration(tx *docstore.Tx, owner string) (int64, error) {
	ref, err := docstore.Doc("users", owner, controlCollection, controlDocument)
	if err != nil {
		return 0, err
	}
	var control map[string]any
	if _, err := tx.Get(ref, &control); err != nil {
		return 0, err
	}
	switch v := control[rules.FieldAccountGeneration].(type) {
	case int64:
		return v, nil
	case float64:
		return int64(v), nil
	default:
		return 0, nil
	}
}

// findByIdempotencyKey looks for a live row of this account generation that carries key.
func findByIdempotencyKey(tx *docstore.Tx, owner, key string, generation int64) (rules.Row, bool, error) {
	filters := []docstore.Filter{{Field: rules.FieldIdempotencyKey, Operator: "==", Value: key}}
	if generation > 0 {
		filters = append(filters, docstore.Filter{Field: rules.FieldAccountGeneration, Operator: "==", Value: generation})
	}
	fields := append(fullProjection(), rules.FieldAccountGeneration, rules.FieldIdempotencyKey)
	parent, err := ownerRef(owner)
	if err != nil {
		return rules.Row{}, false, err
	}
	rows, err := scanItems(tx.ScanChildren, parent, itemScan{filters: filters, fields: fields, maxDocs: rules.ScanPage, raw: true})
	if err != nil {
		return rules.Row{}, false, err
	}
	for _, row := range rows {
		stored, stamped := row.Fields[rules.FieldAccountGeneration].(int64)
		if generation == 0 && stamped && stored != 0 {
			continue
		}
		if !row.Fields.Deleted() {
			return row, true, nil
		}
	}
	return rules.Row{}, false, nil
}

// checkSources refuses a create whose source conversation is missing, soft-deleted or
// still recording. With source links off, only a conversation with a pending removal is
// checked, which is the commit fence Python keeps when its preflight is disabled.
func (s *Store) checkSources(tx *docstore.Tx, owner string, sources []string) error {
	checked := map[string]bool{}
	for _, id := range sources {
		if checked[id] {
			continue
		}
		checked[id] = true
		if !s.cfg.SourceLinks {
			pending, err := removalPending(tx, owner, id)
			if err != nil {
				return err
			}
			if !pending {
				continue
			}
		}
		state, err := conversationState(mutationGet(tx, owner), id)
		if err != nil {
			return err
		}
		if !state.Visible {
			return ErrSourceUnavailable
		}
	}
	return nil
}

func removalPending(tx *docstore.Tx, owner, conversationID string) (bool, error) {
	sum := sha256.Sum256([]byte(conversationID))
	ref, err := docstore.Doc("users", owner, removalsCollection, hex.EncodeToString(sum[:]))
	if err != nil {
		return false, err
	}
	var marker map[string]any
	return tx.Get(ref, &marker)
}

// Mutate applies one decision per id, all in one transaction: every row is read, every
// decision is made against the state it would overwrite, and either all writes commit or
// none do. It returns the decisions in id order.
func (s *Store) Mutate(ctx context.Context, call apix.Call, mutation rules.Mutation, ids []string, options actionitems.MutationOptions, decide Decide) ([]rules.Write, error) {
	owner := call.Tenant()
	writes := make([]rules.Write, len(ids))
	var current []rules.Fields
	plan := effectsPlan{mutation: mutation, ids: ids, marker: options.CompletionMarker, vectorIDs: options.VectorIDs}
	err := s.commit(ctx, call, plan, func(tx *docstore.Tx) (bool, error) {
		// Firestore requires every read of a transaction before its first write.
		current = make([]rules.Fields, len(ids))
		found := make([]bool, len(ids))
		read := getItem
		if mutation == rules.MutationUpdate || mutation == rules.MutationToggle {
			read = visibleItem
		}
		for i, id := range ids {
			var err error
			if current[i], found[i], err = read(mutationGet(tx, owner), id); err != nil {
				return false, err
			}
		}
		changed := false
		for i, id := range ids {
			write, err := decide(id, found[i], current[i])
			if err != nil {
				return false, err
			}
			writes[i] = write
			if !write.Changed {
				continue
			}
			ref, err := itemRef(owner, id)
			if err != nil {
				return false, err
			}
			if err := tx.Update(ref, map[string]any(write.Fields)); err != nil {
				return false, err
			}
			changed = true
		}
		return changed, nil
	})
	if err == nil {
		s.mirrorWrites(ctx, call, mutation, ids, current, writes)
	}
	return writes, err
}

// deleteChunk is the most deletes one transaction carries.
const deleteChunk = actionitems.DeleteChunk

// Delete removes rows by id in transactions of at most 499. Within a chunk the rows are
// read, screened and deleted atomically. Deleting an id that does not exist is not an error.
// A chunk that is refused ends the request; earlier chunks stay deleted, and no chunk is
// ever half applied.
func (s *Store) Delete(ctx context.Context, call apix.Call, mutation rules.Mutation, ids []string, screen Screen) error {
	owner := call.Tenant()
	for part, start := 0, 0; start < len(ids); part, start = part+1, start+deleteChunk {
		chunk := ids[start:min(len(ids), start+deleteChunk)]
		plan := effectsPlan{mutation: mutation, ids: chunk, part: part}
		err := s.commit(ctx, call, plan, func(tx *docstore.Tx) (bool, error) {
			return deleteRows(tx, owner, chunk, screen, getItem)
		})
		if err != nil {
			return err
		}
	}
	return nil
}

// DeleteOne checks the source in the same transaction. Batch reconciliation
// still sees all stored rows, even for a final chunk of one.
func (s *Store) DeleteOne(ctx context.Context, call apix.Call, id string, screen Screen) error {
	owner := call.Tenant()
	plan := effectsPlan{mutation: rules.MutationDelete, ids: []string{id}}
	return s.commit(ctx, call, plan, func(tx *docstore.Tx) (bool, error) {
		return deleteRows(tx, owner, plan.ids, screen, visibleItem)
	})
}

func deleteRows(tx *docstore.Tx, owner string, ids []string, screen Screen, read func(tenantGet, string) (rules.Fields, bool, error)) (bool, error) {
	rows := make([]rules.Fields, len(ids))
	for i, id := range ids {
		fields, found, err := read(mutationGet(tx, owner), id)
		if err != nil {
			return false, err
		}
		if found {
			rows[i] = fields
		}
	}
	if screen != nil {
		if err := screen(rows); err != nil {
			return false, err
		}
	}
	changed := false
	for i, id := range ids {
		if rows[i] == nil {
			continue
		}
		ref, err := itemRef(owner, id)
		if err != nil {
			return false, err
		}
		if err := tx.Delete(ref); err != nil {
			return false, err
		}
		changed = true
	}
	return changed, nil
}
