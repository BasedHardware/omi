package docstore

import (
	"errors"
	"slices"
)

// PageDeletions checks a page in this snapshot. Missing map entries are live.
// A ten-source page first probes the collection without ordering by deleted_at:
// older markers need not carry that field.
func (t TenantReadTx) PageDeletions(ids []string) (DeletedSet, error) {
	gone, _, err := t.tx.PageDeletions(ids)
	return gone, err
}

// PageDeletions also reports billed marker reads for callers with a list budget.
func (tx *Tx) PageDeletions(ids []string) (DeletedSet, int, error) {
	for _, id := range ids {
		if id != "" && !StorableID(id) {
			return nil, 0, ErrDeletionsUnread
		}
	}
	t := TenantReadTx{tx: tx}
	ids = slices.Compact(slices.Sorted(slices.Values(ids)))
	ids = slices.DeleteFunc(ids, func(id string) bool { return id == "" })
	if len(ids) < 10 {
		d, err := t.DeletedConversations(ids)
		return d, len(ids), err
	}
	if len(ids) > maxDeletedLookups {
		return nil, 0, ErrDeletionsUnread
	}
	probe, err := t.ScanChildren(nil, GroupScan{Collection: "deleted_conversations", Fields: []string{"deleted_at"}, Limit: 1})
	if err != nil {
		return nil, 1, errors.Join(ErrDeletionsUnread, err)
	}
	gone := DeletedSet{}
	reads := 1
	if len(probe) == 0 {
		return gone, reads, nil
	}
	for chunk := range slices.Chunk(ids, maxMasked) {
		hits, err := t.GetMasked("deleted_conversations", chunk, []string{"deleted_at"})
		if err != nil {
			return nil, reads, errors.Join(ErrDeletionsUnread, err)
		}
		before := len(gone)
		for i, hit := range hits {
			if hit.Exists {
				gone[chunk[i]] = true
			}
		}
		reads += max(1, len(gone)-before)
	}
	return gone, reads, nil
}

// VisibleRecords keeps unlinked rows and rows with no marked source. Check the
// whole page together, before projecting away any of the source references.
func VisibleRecords[T any](tx TenantReadTx, rows []T, sources func(T) []string) ([]T, error) {
	refs := make([][]string, len(rows))
	var ids []string
	for i, row := range rows {
		refs[i] = sources(row)
		ids = append(ids, refs[i]...)
	}
	gone, err := tx.PageDeletions(ids)
	if err != nil {
		return nil, err
	}
	kept := rows[:0]
	for i, row := range rows {
		if !slices.ContainsFunc(refs[i], func(id string) bool { return gone[id] }) {
			kept = append(kept, row)
		}
	}
	return kept, nil
}
