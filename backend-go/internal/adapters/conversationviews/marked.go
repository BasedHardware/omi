package conversationviews

import (
	"context"
	"errors"
	"fmt"
	"maps"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// markers is what a page knows of its rows' deletion markers, by document id.
type markers map[string]*marker

type marker struct {
	ids  []string // what deleted_conversations can name the row by
	read bool
	gone bool
}

// add records a row to check. A row first seen without its stored id is checked again with it.
func (m markers) add(st readmodel.Stored) {
	row, ids := m[st.ID], st.MarkerIDs()
	if row == nil {
		m[st.ID] = &marker{ids: ids}
	} else if len(ids) > len(row.ids) {
		row.ids, row.read = ids, false
	}
}

// check reads the markers not read yet in one batch and reports whether any row is deleted.
func (m markers) check(tx docstore.TenantReadTx) (bool, error) {
	var ids []string
	var rows []*marker
	for _, row := range m {
		if !row.read {
			for _, id := range row.ids {
				ids, rows = append(ids, id), append(rows, row)
			}
		}
	}
	found, err := tx.GetMany("deleted_conversations", ids)
	if err != nil {
		return false, err
	}
	gone := false
	for i, snap := range found {
		rows[i].read = true
		rows[i].gone = rows[i].gone || snap.Exists
		gone = gone || snap.Exists
	}
	return gone, nil
}

// fillUnmarked is fill without the rows whose deletion marker exists. The markers of a page are
// read in one batch, in the page's snapshot. A deleted row must not hide the live one behind it,
// nor fail the page, so a page that met one is filled again without it, reading markers ahead of
// the rows; it is charged as the one page it replaces. A page whose markers cannot be read is
// refused: an empty page would tell the phone that its live conversation is gone.
func (s *Store) fillUnmarked(ctx context.Context, tx docstore.TenantReadTx, req readmodel.ListRequest, mode readmodel.HomeMode, b *viewBudget, loader *bool) (readmodel.PageResult, readmodel.HomeMode, error) {
	hide, charged := &hidden{tx: tx, marked: markers{}}, b.Charged
	for {
		b.Charged, *loader = charged, false
		result, served, err := s.fill(ctx, tx, req, mode, hide, b, loader)
		gone, unread := hide.marked.check(tx)
		if unread != nil {
			return readmodel.PageResult{}, served, markerUnread(unread)
		}
		if !gone {
			return result, served, err
		}
		hide.ahead = true
	}
}

func markerUnread(err error) error { return fmt.Errorf("%w: %w", readmodel.ErrMarkerUnread, err) }

// hidden is what fill knows of deleted rows. ahead is set once a page met one: more may follow it,
// and one pass for each would read the page over and over.
type hidden struct {
	tx     docstore.TenantReadTx
	marked markers
	ahead  bool
}

// The first and the largest number of rows whose markers are read ahead in one batch.
const (
	minAhead = 8
	maxAhead = 128
)

// hiddenSource reads the rows known to be deleted as soft-deleted ones, which every list hides.
type hiddenSource struct {
	readmodel.Source
	*hidden
}

func (h hiddenSource) Window(q readmodel.Query, each func(readmodel.Stored) (bool, error)) error {
	if !h.ahead {
		return h.Source.Window(q, each)
	}
	var held []readmodel.Stored
	size, stopped := minAhead, false
	flush := func() (bool, error) {
		rows := held
		held, size = nil, min(2*size, maxAhead)
		for _, st := range rows {
			h.marked.add(st)
		}
		if _, err := h.marked.check(h.tx); err != nil {
			return true, markerUnread(err)
		}
		for _, st := range rows {
			if stop, err := each(h.hide(st)); stop || err != nil {
				return true, err
			}
		}
		return false, nil
	}
	err := h.Source.Window(q, func(st readmodel.Stored) (bool, error) {
		if held = append(held, st); len(held) < size {
			return false, nil
		}
		var err error
		stopped, err = flush()
		return stopped, err
	})
	if err == nil && !stopped {
		_, err = flush()
	}
	return err
}

func (h hiddenSource) Hydrate(ids, fields []string) (map[string]readmodel.Stored, error) {
	rows, err := h.Source.Hydrate(ids, fields)
	for id, st := range rows {
		rows[id] = h.hide(st)
	}
	return rows, err
}

func (h hiddenSource) hide(st readmodel.Stored) readmodel.Stored {
	if row := h.marked[st.ID]; row != nil && row.gone {
		st.Fields = maps.Clone(st.Fields)
		st.Fields["deleted"] = true
	}
	return st
}

func preparedListRow(cards *disclosure.Cards, id string, row readmodel.Row, ok bool, err error) (readmodel.Row, bool, error) {
	if err != nil && !errors.Is(err, readmodel.ErrBudgetExhausted) && !errors.Is(err, readmodel.ErrUnprovable) {
		return nil, false, raise(reasonRowprepRaises)
	}
	if err != nil || !ok {
		return row, ok, err
	}
	return ownerListRow(cards, id, row)
}

// Home and folder rows already contain the prepared lines. Use the
// snapshot's document ID for source claims, as for the deletion marker.
func ownerListRow(cards *disclosure.Cards, id string, row readmodel.Row) (readmodel.Row, bool, error) {
	if !truthy(row["v3_recording_ids"]) {
		return row, true, nil
	}
	if stored := row["id"]; stored != nil && stored != id {
		return nil, false, nil
	}
	row["id"] = id
	allowed, err := cards.Allowed(row)
	if err != nil || !allowed {
		return nil, false, err
	}
	view, reduced, err := cards.Project(row)
	if errors.Is(err, disclosure.ErrHidden) {
		return nil, false, nil
	}
	if reduced && row["is_locked"] == true {
		view["is_locked"] = true
	}
	return view, err == nil, err
}
