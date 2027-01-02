package actionitems

import (
	"context"
	"maps"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func receipt(r rules.Receipt) apix.Output { return apix.Output{Body: wireReceipt(r)} }

// distinct returns ids without repeats, first occurrence first.
func distinct(ids []string) []string {
	seen := make(map[string]bool, len(ids))
	out := make([]string, 0, len(ids))
	for _, id := range ids {
		if !seen[id] {
			seen[id] = true
			out = append(out, id)
		}
	}
	return out
}

// reorder sets sort order and indent level on up to 500 items in one transaction: every
// entry is applied or none is. A missing item is reported, never created; an entry that
// names neither field is a no-op. There is no deleted or locked check, as in Python
// (backend/database/action_items.py:1665-1692).
func (u unit) reorder(ctx context.Context, call apix.Call, entries []rules.Reorder) (rules.Receipt, error) {
	if len(entries) == 0 {
		return rules.Receipt{}, nil
	}
	now := u.cfg.Clock.Now()
	var out rules.Receipt
	pending := make(map[string]rules.Fields, len(entries))
	updates := make([]string, 0, len(entries))
	for _, entry := range entries {
		fields, changes := rules.ReorderFields(entry, now)
		if !changes {
			out.Noop = append(out.Noop, entry.ID)
			continue
		}
		if earlier := pending[entry.ID]; earlier != nil {
			maps.Copy(earlier, fields)
		} else {
			pending[entry.ID] = fields
		}
		updates = append(updates, entry.ID)
	}
	if len(updates) == 0 {
		return out, nil
	}
	ids := distinct(updates)
	writes, err := u.p.Writer.Mutate(ctx, call, rules.MutationReorder, ids, MutationOptions{},
		func(id string, found bool, current rules.Fields) (rules.Write, error) {
			if !found || current.Hidden() {
				return rules.Write{}, nil
			}
			return rules.Write{Fields: pending[id], Changed: true}, nil
		})
	if err != nil {
		return rules.Receipt{}, known(err)
	}
	// Python reports each entry in request order, even when one write covers several.
	for i, write := range writes {
		if !write.Changed {
			delete(pending, ids[i])
		}
	}
	for _, id := range updates {
		if pending[id] != nil {
			out.Updated = append(out.Updated, id)
		} else {
			out.Missing = append(out.Missing, id)
		}
	}
	return out, nil
}

// syncBatch reports each successful entry, including repeated IDs, but only
// reports missing and locked IDs once.
func (u unit) syncBatch(ctx context.Context, call apix.Call, entries []rules.SyncEntry) (rules.Receipt, error) {
	var out rules.Receipt
	if len(entries) == 0 {
		return out, nil
	}
	now := u.cfg.Clock.Now()
	access, err := u.p.Writer.Sync(ctx, call, entries, now)
	if err != nil {
		return out, known(err)
	}
	for i, entry := range entries {
		switch access[i] {
		case rules.AccessMissing:
			out.Missing = append(out.Missing, entry.ID)
		case rules.AccessLocked:
			out.Locked = append(out.Locked, entry.ID)
		case rules.AccessAllowed:
			if len(rules.SyncPatch(entry, now)) > 0 {
				out.Updated = append(out.Updated, entry.ID)
			}
		}
	}
	slices.Sort(out.Missing)
	out.Missing = slices.Compact(out.Missing)
	out.Locked = distinct(out.Locked)
	return out, nil
}

// sources are the conversations a new task cites: its own conversation and every
// conversation evidence reference (backend/utils/task_intelligence/task_source_validation.py:14-31).
func sources(drafts ...rules.Draft) []string {
	var out []string
	for _, draft := range drafts {
		if draft.ConversationID != nil {
			out = append(out, *draft.ConversationID)
		}
		for _, ref := range draft.Provenance {
			if ref.Kind == "conversation" {
				out = append(out, ref.ID)
			}
		}
	}
	return distinct(out)
}

func (u unit) create(ctx context.Context, call apix.Call, req createRequest) (itemWire, error) {
	if refused := u.checkLinks(ctx, call, req.draft.GoalID, req.draft.WorkstreamID); refused != nil {
		return itemWire{}, refused
	}
	created, err := u.p.Writer.Create(ctx, call, CreateOrder{
		Mutation: rules.MutationCreate, Count: 1, IdempotencyKey: req.key, Sources: sources(req.draft),
		Now: u.cfg.Clock.Now(),
		Build: func(stamp rules.Stamp) []rules.Fields {
			return []rules.Fields{rules.CreateFields(req.draft, stamp)}
		},
	})
	if err != nil {
		return itemWire{}, known(err)
	}
	if len(created.Rows) != 1 {
		return itemWire{}, errRowMalformed()
	}
	// A keyed retry answers with the row as it is now, which may have been edited since.
	return shown(created.Rows[0].ID, created.Rows[0].Fields)
}

func (u unit) createBatch(ctx context.Context, call apix.Call, drafts []rules.Draft) (createdBatchWire, error) {
	if len(drafts) == 0 {
		return createdBatchWire{ActionItems: []itemWire{}}, nil
	}
	for _, draft := range drafts {
		if refused := u.checkLinks(ctx, call, draft.GoalID, draft.WorkstreamID); refused != nil {
			return createdBatchWire{}, refused
		}
	}
	created, err := u.p.Writer.Create(ctx, call, CreateOrder{
		Mutation: rules.MutationCreateBatch, Count: len(drafts), Sources: sources(drafts...), Now: u.cfg.Clock.Now(),
		Build: func(stamp rules.Stamp) []rules.Fields {
			out := make([]rules.Fields, 0, len(drafts))
			for _, draft := range drafts {
				out = append(out, rules.CreateFields(draft, stamp))
			}
			return out
		},
	})
	if err != nil {
		return createdBatchWire{}, known(err)
	}
	items := wireRows(created.Rows, false)
	return createdBatchWire{ActionItems: items, CreatedCount: len(items)}, nil
}

// update changes one item. The item is read once before the write, only to validate the
// goal and workstream it would end up linked to; the decision that the item exists, is not
// deleted and is not locked is made again inside the transaction that writes, and the
// response is the row that transaction left.
func (u unit) update(ctx context.Context, call apix.Call, req updateRequest) (itemWire, error) {
	before, err := u.requireVisible(ctx, call, req.id)
	if err != nil {
		return itemWire{}, err
	}
	now := u.cfg.Clock.Now()
	patch := rules.UpdatePatch(req.change, now)
	goalID, workstreamID, _ := rules.LinksOf(before, patch)
	if refused := u.checkLinks(ctx, call, goalID, workstreamID); refused != nil {
		return itemWire{}, refused
	}
	var options MutationOptions
	if _, ok := patch[rules.FieldDescription]; ok {
		options.VectorIDs = []string{req.id}
	}
	return u.mutateOne(ctx, call, rules.MutationUpdate, req.id, options, patch, now)
}

func (u unit) requireVisible(ctx context.Context, call apix.Call, id string) (rules.Fields, error) {
	fields, found, err := u.p.Reader.Get(ctx, call, id, true)
	if err != nil {
		return nil, known(err)
	}
	return fields, admit(found, fields)
}

func (u unit) toggle(ctx context.Context, call apix.Call, req toggleRequest) (itemWire, error) {
	now := u.cfg.Clock.Now()
	if _, err := u.requireVisible(ctx, call, req.id); err != nil {
		return itemWire{}, err
	}
	patch := rules.CompletionPatch(req.completed, now)
	// The completion time this request stamps identifies its completion to the effects job:
	// the sharer of a shared task is told only while the stored row still carries it.
	var marker *time.Time
	if stamped, ok := patch.Instant(rules.FieldCompletedAt); ok && req.completed {
		marker = &stamped
	}
	return u.mutateOne(ctx, call, rules.MutationToggle, req.id, MutationOptions{CompletionMarker: marker}, patch, now)
}

// mutateOne applies a prepared patch to one item inside the transaction that also decides
// whether the caller may touch it, and answers with the row as that transaction left it.
func (u unit) mutateOne(ctx context.Context, call apix.Call, mutation rules.Mutation, id string, options MutationOptions, patch rules.Fields, now time.Time) (itemWire, error) {
	writes, err := u.p.Writer.Mutate(ctx, call, mutation, []string{id}, options,
		func(_ string, found bool, current rules.Fields) (rules.Write, error) {
			if refused := admit(found, current); refused != nil {
				return rules.Write{}, refused
			}
			return rules.Update(current, patch, now), nil
		})
	if err != nil {
		return itemWire{}, known(err)
	}
	if len(writes) != 1 {
		return itemWire{}, errRowMalformed()
	}
	return shown(id, writes[0].After)
}

func (u unit) remove(ctx context.Context, call apix.Call, id string) (struct{}, error) {
	if _, err := u.requireVisible(ctx, call, id); err != nil {
		return struct{}{}, err
	}
	err := u.p.Writer.Delete(ctx, call, rules.MutationDelete, []string{id}, func(rows []rules.Fields) error {
		return admit(len(rows) == 1 && rows[0] != nil, rows[0])
	})
	return struct{}{}, known(err)
}

func anyLocked(rows []rules.Fields) bool {
	return slices.ContainsFunc(rows, func(row rules.Fields) bool { return row != nil && row.Locked() && !row.Deleted() && !row.Hidden() })
}

// removeMany deletes up to 10,000 items. A request that fits one transaction is screened
// for a locked item and deleted atomically. A larger one is first screened as a whole, as in
// Python (backend/routers/action_items.py:936-941), so a locked item anywhere refuses it
// before anything is deleted; each transaction then screens its own rows again. Every
// requested id is reported deleted, whether or not it existed.
func (u unit) removeMany(ctx context.Context, call apix.Call, ids []string) (deletedWire, error) {
	unique := distinct(ids)
	if len(unique) > DeleteChunk {
		for chunk := range slices.Chunk(unique, rules.ScanPage) {
			rows, err := u.p.Reader.GetMany(ctx, call, chunk)
			if err != nil {
				return deletedWire{}, known(err)
			}
			if anyLocked(rows) {
				return deletedWire{}, errItemsLocked()
			}
		}
	}
	err := u.p.Writer.Delete(ctx, call, rules.MutationDelete, unique, func(rows []rules.Fields) error {
		if anyLocked(rows) {
			return errItemsLocked()
		}
		return nil
	})
	if err != nil {
		return deletedWire{}, known(err)
	}
	return deletedWire{Status: "Ok", DeletedCount: len(ids), DeletedIDs: ids}, nil
}
