package conversationviews

import (
	"path"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// A cache belongs to one fenced page. An absent result is never permission
// to show the row. Keep failed lookups out of subsequent batches as well.
type pageMarkers map[string]markerState

type markerState struct {
	gone, checked bool
}

func (m pageMarkers) load(ids []string, b *viewBudget, lookup func([]string) (docstore.DeletedSet, error)) error {
	var missing []string
	for _, id := range ids {
		if _, ok := m[id]; !ok {
			m[id] = markerState{}
			missing = append(missing, id)
		}
	}
	if len(missing) == 0 {
		return nil
	}
	if err := b.charge(len(missing)); err != nil {
		return err
	}
	gone, err := lookup(missing)
	if err != nil {
		// Discard every result on failure. Lists require a complete check,
		// while transcript search can count unreadable rows.
		gone = nil
	}
	for _, id := range missing {
		marked, checked := gone[id]
		m[id] = markerState{marked, checked}
	}
	return nil
}

func candidateIDs(row docstore.ScanRow) []string {
	return (readmodel.Stored{ID: path.Base(row.Path), Fields: row.Fields}).MarkerIDs()
}

func (m pageMarkers) check(rows []docstore.ScanRow, b *viewBudget, lookup func([]string) (docstore.DeletedSet, error)) error {
	var ids []string
	for _, row := range rows {
		ids = append(ids, candidateIDs(row)...)
	}
	if err := m.load(ids, b, lookup); err != nil {
		return err
	}
	// Unlike transcript search, a folder page cannot report partial coverage.
	for _, id := range ids {
		if !m[id].checked {
			return folderFallback()
		}
	}
	return nil
}

func (m pageMarkers) visible(ids []string) error {
	for _, id := range ids {
		if !m[id].checked {
			return docstore.ErrDeletionsUnread
		}
		if m[id].gone {
			return ErrMissing
		}
	}
	return nil
}
