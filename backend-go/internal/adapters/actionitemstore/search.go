package actionitemstore

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// SearchCandidates shares the scan budget across completed and open tasks.
// Open tasks precede completed ones on equal term overlap.
func (s *Store) SearchCandidates(ctx context.Context, call apix.Call) ([]rules.Row, error) {
	now := s.clock.Now()
	since := now.Add(-365 * 24 * time.Hour)
	meter := s.meter(Budget{Deadline: now.Add(3 * time.Second), MaxDocuments: 2200})
	var rows []rules.Row
	err := s.readWithCounts(ctx, call, func(tx *docstore.Tx, owner string) error {
		documents := 0
		r := bucketReader{hosted: true, tx: tx, owner: owner, query: ListQuery{Start: &since}, meter: meter, documents: &documents}
		done, err := r.bucket(new(true), 50)
		if err != nil {
			return err
		}
		open, err := r.searchOpen(ctx)
		if err != nil {
			return err
		}
		rows = rules.Join(open, done)
		return nil
	})
	return rows, err
}

func (r bucketReader) searchOpen(ctx context.Context) ([]rules.Row, error) {
	const limit = 1000
	before := *r.documents
	open, err := r.bucket(new(false), limit)
	if err != nil || len(open) >= limit || !r.meter.open() {
		return open, err
	}
	if *r.documents-before < rules.ScanBudget(limit) {
		canonical, total, e := r.completionCounts(ctx)
		if e != nil || canonical == total || !r.meter.open() {
			return open, e
		}
	}
	extra, err := r.scan(nil, min(r.meter.remaining, rules.LegacyScanBudget(limit)))
	if err != nil {
		return nil, err
	}
	return rules.MergeLegacy(open, extra, limit), nil
}

// SearchHits checks the ranked hits and their sources in one tenant snapshot.
func (s *Store) SearchHits(ctx context.Context, call apix.Call, ids []string) ([]rules.Row, error) {
	if len(ids) == 0 {
		return nil, nil
	}
	var rows []rules.Row
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var err error
		rows, err = searchHits(tx, ids)
		return err
	})
	return rows, err
}

func searchHits(tx docstore.TenantReadTx, ids []string) ([]rules.Row, error) {
	hits, err := tx.GetMany(itemsCollection, ids)
	if err != nil {
		return nil, err
	}
	var rows []rules.Row
	var sources []string
	for i, hit := range hits {
		f := rules.Fields(hit.Fields)
		if !hit.Exists || f.Deleted() || f.Locked() || f.Hidden() {
			continue
		}
		if raw := f[rules.FieldConversationID]; raw != nil && raw != "" {
			id, ok := raw.(string)
			if !ok || !docstore.StorableID(id) {
				return nil, docstore.ErrPath
			}
			sources = append(sources, id)
		}
		rows = append(rows, rules.Row{ID: ids[i], Fields: f})
	}
	removed, err := tx.DeletedConversations(sources)
	if err != nil {
		return nil, err
	}
	visible := rows[:0]
	for _, row := range rows {
		if !removed[row.Fields.Text(rules.FieldConversationID)] {
			visible = append(visible, row)
		}
	}
	return visible, nil
}
