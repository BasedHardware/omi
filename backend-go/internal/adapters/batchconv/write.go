package batchconv

import (
	"maps"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type pendingWrite struct {
	ref         docstore.Ref
	fields      map[string]any
	create, set bool
}

func (r *Reader) writeGroup(group batch.ConversationWriteGroup) error {
	outputs := receiptIDs(group.Receipt)
	ids := slices.Clone(outputs)
	for _, mutation := range group.Mutations {
		if mutation.Row.Collection == "conversations" {
			ids = append(ids, mutation.Row.ID)
		}
	}
	if err := r.checkIDs(ids); err != nil {
		return err
	}
	writes := make([]pendingWrite, 0, len(group.Mutations))
	seen := make(map[batch.ConversationRow]bool)
	for _, mutation := range group.Mutations {
		if seen[mutation.Row] {
			return ErrPlan
		}
		seen[mutation.Row] = true
		write, err := r.prepareWrite(mutation, group.Receipt)
		if err != nil {
			return err
		}
		writes = append(writes, write)
	}
	for _, write := range writes {
		if err := write.apply(r.tx); err != nil {
			return err
		}
	}
	return nil
}

func (r *Reader) prepareWrite(m batch.ConversationMutation, receipt batch.AssignmentReceipt) (pendingWrite, error) {
	ref, err := r.rowRef(m.Row)
	if err != nil {
		return pendingWrite{}, err
	}
	current, err := r.readRow(m.Row)
	if err != nil {
		return pendingWrite{}, err
	}
	if len(m.Fields) == 0 && len(m.RemoveFields) == 0 {
		return pendingWrite{}, ErrPlan
	}
	fields, err := firestoreFields(m.Fields)
	if err != nil {
		return pendingWrite{}, err
	}
	if m.Row.Collection == "sync_assignment" {
		if m.Delete || len(m.RemoveFields) != 0 || !onlyIndexEntries(fields) {
			return pendingWrite{}, ErrPlan
		}
		return pendingWrite{ref: ref, fields: fields, set: true}, nil
	}
	if m.Row.Collection != "conversations" || m.Delete {
		return pendingWrite{}, ErrPlan
	}
	remove := slices.Clone(m.RemoveFields)
	output, primary := slices.IndexFunc(receipt.Outputs, func(out batch.ProjectionOutput) bool {
		return out.ConversationID == m.Row.ID
	}), m.Row.ID == receipt.ConversationID
	if output >= 0 || primary {
		if truthy(current.fields["deleted"]) || (output >= 0 && receipt.Outputs[output].Created != (current.fields == nil)) {
			return pendingWrite{}, batch.ErrProjectionConflict
		}
		if correctionErr := r.verifyCorrections(m.Row.ID, current.fields, fields); correctionErr != nil {
			return pendingWrite{}, correctionErr
		}
		extra, protectionErr := r.protect(fields, current.fields)
		if protectionErr != nil {
			return pendingWrite{}, protectionErr
		}
		remove = append(append(remove, extra...), "client_processing")
	} else if current.fields == nil || hasProtectedFields(fields) {
		return pendingWrite{}, ErrPlan
	}
	return conversationWrite(ref, current.fields, fields, remove)
}

func (w pendingWrite) apply(tx *docstore.Tx) error {
	switch {
	case w.create:
		return tx.Create(w.ref, w.fields)
	case w.set:
		return tx.Set(w.ref, w.fields)
	default:
		return tx.Update(w.ref, w.fields)
	}
}

// CLEANUP-NOTE: replace snapshot-and-Set with a masked Update once docstore
// exposes field deletion. The snapshot is already in the transaction read set.
func conversationWrite(ref docstore.Ref, current, fields map[string]any, remove []string) (pendingWrite, error) {
	write := pendingWrite{ref: ref, fields: fields, create: current == nil}
	if current == nil {
		for _, field := range remove {
			if err := place(fields, field, nil, true); err != nil {
				return pendingWrite{}, err
			}
		}
		return write, nil
	}
	if len(remove) == 0 {
		return write, nil
	}
	merged := maps.Clone(current)
	for path, val := range fields {
		if err := place(merged, path, val, false); err != nil {
			return pendingWrite{}, err
		}
	}
	for _, path := range remove {
		if err := place(merged, path, nil, true); err != nil {
			return pendingWrite{}, err
		}
	}
	write.fields, write.set = merged, true
	return write, nil
}

func place(row map[string]any, path string, val any, remove bool) error {
	field, child, nested := strings.Cut(path, ".")
	if field == "" {
		return ErrPlan
	}
	if !nested {
		if remove {
			delete(row, field)
		} else {
			row[field] = val
		}
		return nil
	}
	next := maps.Clone(value[map[string]any](row, field))
	if next == nil {
		if remove {
			return nil
		}
		next = make(map[string]any)
	}
	row[field] = next
	return place(next, child, val, remove)
}

func onlyIndexEntries(fields map[string]any) bool {
	_, ok := fields["entries"].([]any)
	return len(fields) == 1 && ok
}
