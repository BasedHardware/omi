package actionitemstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// commit admits effects before the transaction and holds the writer ticket
// from staging the changes through the final commit or abort.
//
// apply must be safe to repeat: Firestore reruns it when the transaction is retried. It
// reports whether it staged any document change.
func (s *Store) commit(ctx context.Context, call apix.Call, plan effectsPlan, apply func(tx *docstore.Tx) (changed bool, err error)) error {
	owner := call.Tenant()
	admitted, err := s.admitEffects(ctx, call, plan)
	if err != nil {
		return err
	}
	// Acquire at most once across retries. A plain update that stages
	// nothing does not enter Python's document write fence.
	var held *ticket
	var changed bool
	err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		var applyErr error
		changed, applyErr = apply(tx)
		if applyErr == nil && held == nil && (changed || plan.deduplicate) {
			t := s.beginTicket(ctx, owner)
			held = &t
		}
		return applyErr
	})
	if held != nil {
		s.finishTicket(ctx, owner, *held)
	}
	if err != nil {
		return classifyWrite(err)
	}
	if plan.batchChanged != nil {
		if changed {
			*plan.batchChanged = true
		}
	} else if changed || plan.deduplicate {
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
		var wrote bool
		var txErr error
		created, wrote, txErr = s.createTx(tx, owner, ids, order)
		return wrote, txErr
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

func (s *Store) createTx(tx *docstore.Tx, owner string, ids []string, order CreateOrder) (Created, bool, error) {
	generation, err := accountGeneration(tx, owner)
	if err != nil {
		return Created{}, false, err
	}
	if order.IdempotencyKey != "" {
		existing, found, findErr := findByIdempotencyKey(tx, owner, order.IdempotencyKey, generation)
		if findErr != nil {
			return Created{}, false, findErr
		}
		if found {
			return Created{Rows: []rules.Row{existing}, Reused: true}, false, nil
		}
	}
	if sourceErr := s.checkSources(tx, owner, order.Sources); sourceErr != nil {
		return Created{}, false, sourceErr
	}
	documents := order.Build(rules.Stamp{Now: order.Now, IdempotencyKey: order.IdempotencyKey, AccountGeneration: generation})
	for _, fields := range documents {
		if linkErr := validateLinks(mutationGet(tx, owner), fields, &generation, false); linkErr != nil {
			return Created{}, false, linkErr
		}
	}
	rows, err := stage(tx, owner, ids, documents)
	return Created{Rows: rows}, len(rows) > 0, err
}

// stage creates one new document per id and returns the rows as written.
func stage(tx *docstore.Tx, owner string, ids []string, documents []rules.Fields) ([]rules.Row, error) {
	rows := make([]rules.Row, 0, len(documents))
	for i, fields := range documents {
		ref, err := itemRef(owner, ids[i])
		if err != nil {
			return nil, err
		}
		if setErr := tx.Create(ref, map[string]any(fields)); setErr != nil {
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
	rows, err := scanItems(tx.ScanChildren, parent, itemScan{filters: filters, fields: fields, maxDocs: int(^uint(0) >> 1), raw: true})
	if err != nil {
		return rules.Row{}, false, err
	}
	for _, row := range rows {
		stored, stamped := row.Fields[rules.FieldAccountGeneration].(int64)
		if generation == 0 && stamped && stored != 0 {
			continue
		}
		if !row.Fields.Deleted() && !row.Fields.Hidden() {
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
		state, err := conversationState(mutationGet(tx, owner), id, false)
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

// Sync follows request order, including repeated edits to one task. Each
// document write holds its own ticket. One list bump covers the committed prefix.
func (s *Store) Sync(ctx context.Context, call apix.Call, entries []rules.SyncEntry, now time.Time) ([]rules.Access, error) {
	ids := make([]string, len(entries))
	for i, entry := range entries {
		ids[i] = entry.ID
	}
	rows, err := s.GetMany(ctx, call, ids)
	if err != nil {
		return nil, err
	}
	owner := call.Tenant()
	access := make([]rules.Access, len(entries))
	changed := false
	defer func() {
		if changed {
			s.bumpListVersion(ctx, owner)
		}
	}()
	for i, entry := range entries {
		access[i] = rules.Admit(rows[i] != nil, rows[i])
		patch := rules.SyncPatch(entry, now)
		if access[i] != rules.AccessAllowed || len(patch) == 0 {
			continue
		}
		var syncErr error
		access[i], syncErr = s.syncOne(ctx, call, owner, i, entry, patch, now, &changed)
		if syncErr != nil {
			return nil, syncErr
		}
	}
	return access, nil
}

func (s *Store) syncOne(ctx context.Context, call apix.Call, owner string, part int, entry rules.SyncEntry, patch rules.Fields, now time.Time, changed *bool) (rules.Access, error) {
	plan := effectsPlan{mutation: rules.MutationSync, ids: []string{entry.ID}, part: part, batchChanged: changed}
	if entry.Description != nil {
		plan.vectorIDs = plan.ids
	}
	var write rules.Write
	var verdict rules.Access
	err := s.commit(ctx, call, plan, func(tx *docstore.Tx) (bool, error) {
		current, found, getErr := getItem(mutationGet(tx, owner), entry.ID)
		if getErr != nil {
			return false, getErr
		}
		verdict = rules.Admit(found, current)
		if verdict != rules.AccessAllowed {
			return false, nil
		}
		write = rules.SyncWrite(current, patch, now)
		ref, refErr := itemRef(owner, entry.ID)
		if refErr != nil {
			return false, refErr
		}
		return true, tx.Update(ref, map[string]any(write.Fields))
	})
	if err != nil {
		return verdict, err
	}
	if done, ok := write.Fields[rules.FieldCompleted].(bool); ok && verdict == rules.AccessAllowed {
		s.mirrorCompletion(ctx, call, entry.ID, write.After, done)
	}
	return verdict, nil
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
		var txErr error
		current, txErr = mutateTx(tx, owner, mutation, ids, decide, writes)
		return hasChangedWrite(writes), txErr
	})
	if err == nil {
		s.mirrorWrites(ctx, call, mutation, ids, current, writes)
	}
	return writes, err
}

func mutateTx(tx *docstore.Tx, owner string, mutation rules.Mutation, ids []string, decide Decide, writes []rules.Write) ([]rules.Fields, error) {
	// Firestore requires every read of a transaction before its first write.
	current := make([]rules.Fields, len(ids))
	found := make([]bool, len(ids))
	for i, id := range ids {
		var getErr error
		if current[i], found[i], getErr = getItem(mutationGet(tx, owner), id); getErr != nil {
			return nil, getErr
		}
	}
	for i, id := range ids {
		write, decideErr := decide(id, found[i], current[i])
		if decideErr != nil {
			return nil, decideErr
		}
		if err := checkMutatedLinks(tx, owner, mutation, current[i], write); err != nil {
			return nil, err
		}
		writes[i] = write
		if !write.Changed {
			continue
		}
		ref, refErr := itemRef(owner, id)
		if refErr != nil {
			return nil, refErr
		}
		if updateErr := tx.Update(ref, map[string]any(write.Fields)); updateErr != nil {
			return nil, updateErr
		}
	}
	return current, nil
}

func checkMutatedLinks(tx *docstore.Tx, owner string, mutation rules.Mutation, before rules.Fields, write rules.Write) error {
	if mutation != rules.MutationUpdate {
		return nil
	}
	if _, _, touched := rules.LinksOf(before, write.Fields); !touched {
		return nil
	}
	same := before["goal_id"] == write.After["goal_id"] && before["workstream_id"] == write.After["workstream_id"]
	return validateLinks(mutationGet(tx, owner), write.After, nil, same)
}

func hasChangedWrite(writes []rules.Write) bool {
	for _, w := range writes {
		if w.Changed {
			return true
		}
	}
	return false
}

// deleteChunk is the most deletes one transaction carries.
const deleteChunk = actionitems.DeleteChunk

// Delete removes rows by id in transactions of at most 499. Within a chunk the rows are
// read, screened and deleted atomically. Deleting an id that does not exist is not an error.
// A chunk that is refused ends the request; earlier chunks stay deleted, and no chunk is
// ever half applied.
func (s *Store) Delete(ctx context.Context, call apix.Call, mutation rules.Mutation, ids []string, screen Screen) error {
	owner := call.Tenant()
	// Python tickets each batch but invalidates the list once. Also invalidate
	// a committed prefix if a later batch fails.
	deleted := false
	defer func() {
		if deleted {
			s.bumpListVersion(ctx, owner)
		}
	}()
	for part, start := 0, 0; start < len(ids); part, start = part+1, start+deleteChunk {
		chunk := ids[start:min(len(ids), start+deleteChunk)]
		plan := effectsPlan{mutation: mutation, ids: chunk, part: part, batchChanged: &deleted}
		err := s.commit(ctx, call, plan, func(tx *docstore.Tx) (bool, error) {
			return deleteRows(tx, owner, chunk, screen)
		})
		if err != nil {
			return err
		}
	}
	return nil
}

func deleteRows(tx *docstore.Tx, owner string, ids []string, screen Screen) (bool, error) {
	rows := make([]rules.Fields, len(ids))
	hidden := make([]bool, len(ids))
	for i, id := range ids {
		fields, found, err := getItem(mutationGet(tx, owner), id)
		if err != nil {
			return false, err
		}
		hidden[i] = found && fields.Hidden()
		if found && !hidden[i] {
			rows[i] = fields
		}
	}
	if err := hideRemovedSources(tx, owner, ids, rows, hidden); err != nil {
		return false, err
	}
	if screen != nil {
		if err := screen(rows); err != nil {
			return false, err
		}
	}
	changed := false
	for i, id := range ids {
		if hidden[i] {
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

// Check resolves the caller's proposed links before an item write.
func (s *Store) Check(ctx context.Context, call apix.Call, goal, stream *string) error {
	fields := rules.Fields{}
	if goal != nil {
		fields["goal_id"] = *goal
	}
	if stream != nil {
		fields["workstream_id"] = *stream
	}
	return s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error { return validateLinks(tx.Get, fields, nil, true) })
}

// Recheck relationships before commit, including the generation for new tasks.
func validateLinks(get tenantGet, fields rules.Fields, generation *int64, allowEnded bool) error {
	for _, kind := range []string{"goal", "workstream"} {
		id, ok := fields[kind+"_id"].(string)
		if !ok {
			continue
		}
		if err := validateOneLink(get, kind, id, fields, generation, allowEnded); err != nil {
			return err
		}
	}
	return nil
}

func validateOneLink(get tenantGet, kind, id string, fields rules.Fields, generation *int64, allowEnded bool) error {
	var linked map[string]any
	exists, err := get([]string{kind + "s", id}, &linked)
	if err != nil {
		return actionitems.ErrLinksUnavailable
	}
	if !exists {
		return &actionitems.LinkConflictError{Message: kind + " does not exist"}
	}
	stored, ok := linked["account_generation"].(int64)
	if !ok {
		stored = 0
	}
	if generation != nil && stored != *generation {
		return &actionitems.LinkConflictError{Message: kind + " account generation mismatch"}
	}
	if kind == "goal" && !allowEnded && isEndedGoal(linked) {
		return &actionitems.LinkConflictError{Message: "ended goal cannot receive new task links"}
	}
	if kind == "workstream" && linked["goal_id"] != fields["goal_id"] {
		return &actionitems.LinkConflictError{Message: "task goal_id must match workstream goal_id"}
	}
	return nil
}

func isEndedGoal(linked map[string]any) bool {
	status := linked["status"]
	return status == "achieved" || status == "abandoned" || status == nil && linked["is_active"] == false
}
