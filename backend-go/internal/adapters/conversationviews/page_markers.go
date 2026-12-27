package conversationviews

import (
	"errors"
	"log/slog"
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
		// Even a partial answer leaves this batch unchecked. The caller
		// counts the affected rows and can still serve other batches.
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
	unread := 0
	for _, row := range rows {
		if errors.Is(m.visible(candidateIDs(row)), docstore.ErrDeletionsUnread) {
			unread++
		}
	}
	if unread > 0 {
		slog.Warn("folder conversations omitted", "count", unread)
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
