package docstore

import (
	"context"
	"strings"
	"time"

	"cloud.google.com/go/firestore"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

// UpdateMaintenance commits a retryable update to a global maintenance
// checkpoint. It cannot address tenant documents.
func (s *Store) UpdateMaintenance(ctx context.Context, id string, apply func(map[string]any) map[string]any) error {
	path, err := Doc("maintenance", id)
	if err != nil {
		return err
	}
	ref := s.client.Doc(path.path)
	return classify(s.client.RunTransaction(ctx, func(_ context.Context, tx *firestore.Transaction) error {
		snapshot, readErr := tx.Get(ref)
		if readErr != nil && status.Code(readErr) != codes.NotFound {
			return readErr
		}
		row := make(map[string]any)
		if readErr == nil {
			row = snapshot.Data()
		}
		fields := apply(row)
		if len(fields) == 0 {
			return nil
		}
		paths := make([]firestore.FieldPath, 0, len(fields))
		for key := range fields {
			paths = append(paths, firestore.FieldPath{key})
		}
		return tx.Set(ref, fields, firestore.Merge(paths...))
	}))
}

// ScanOrder specifies indexed field ordering for bounded collection-group scans.
type ScanOrder struct {
	Field      string
	Descending bool
}

// GroupScan selects indexed fields. Ties are ordered by document path. Cursor
// values must match Orders, followed by the stored relative document path.
type GroupScan struct {
	Collection string
	Filters    []Filter
	Orders     []ScanOrder
	Fields     []string
	After      []any
	AfterPath  string
	Limit      int
	// Offset skips up to 500 rows. Offset and cursor paging are mutually exclusive.
	Offset int
	// DocumentIDDescending reverses the document-path tie break.
	DocumentIDDescending bool
	// FullDocument opts a child scan out of field projection.
	FullDocument bool
	// StartPath bounds an ascending document-key child scan inclusively.
	StartPath string
}

// maxPageRows is the largest page a scan may read: Python pages its largest reads (a
// 500-item limit) with limit+1 windows, and a narrower window costs Go an extra query.
const maxPageRows = 501

func (s GroupScan) validPage() bool {
	return s.Limit > 0 && s.Limit <= maxPageRows && s.Offset >= 0 && s.Offset <= 500 &&
		(s.AfterPath != "" || len(s.After) == 0) && (s.Offset == 0 || s.AfterPath == "")
}

func (s GroupScan) orderPage(query firestore.Query) firestore.Query {
	direction := firestore.Asc
	if s.DocumentIDDescending {
		direction = firestore.Desc
	}
	return query.OrderBy(firestore.DocumentID, direction).Offset(s.Offset)
}

// ScanRow contains indexed metadata rather than an unrestricted document.
type ScanRow struct {
	Path       string
	Fields     map[string]any
	UpdateTime time.Time
}

// ScanGroup reads one bounded page of projected metadata.
func (s *Store) ScanGroup(ctx context.Context, scan GroupScan) ([]ScanRow, error) {
	return s.scanProjected(ctx, scan, true)
}

// ScanCollection reads one bounded page from an explicitly named root collection.
func (s *Store) ScanCollection(ctx context.Context, scan GroupScan) ([]ScanRow, error) {
	return s.scanProjected(ctx, scan, false)
}

func (s *Store) scanProjected(ctx context.Context, scan GroupScan, group bool) ([]ScanRow, error) {
	if scan.FullDocument || scan.StartPath != "" || !scan.validPage() || scan.Collection == "" || strings.Contains(scan.Collection, "/") || len(scan.Fields) == 0 {
		return nil, ErrPath
	}
	q := s.client.Collection(scan.Collection).Select(scan.Fields...)
	if group {
		q = s.client.CollectionGroup(scan.Collection).Select(scan.Fields...)
	}
	for _, f := range scan.Filters {
		q = q.Where(f.Field, f.Operator, f.Value)
	}
	for _, order := range scan.Orders {
		direction := firestore.Asc
		if order.Descending {
			direction = firestore.Desc
		}
		q = q.OrderBy(order.Field, direction)
	}
	q = scan.orderPage(q)
	if scan.AfterPath != "" {
		ref := s.client.Doc(scan.AfterPath)
		if ref == nil || len(scan.After) != len(scan.Orders) {
			return nil, ErrPath
		}
		values := append(append([]any(nil), scan.After...), ref)
		q = q.StartAfter(values...)
	}
	rows, err := q.Limit(scan.Limit).Documents(ctx).GetAll()
	if err != nil {
		return nil, classify(err)
	}
	result := make([]ScanRow, 0, len(rows))
	for _, row := range rows {
		_, path, _ := strings.Cut(row.Ref.Path, "/documents/")
		result = append(result, ScanRow{Path: path, Fields: row.Data(), UpdateTime: row.UpdateTime})
	}
	return result, nil
}
