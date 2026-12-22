package docstore

import (
	"strings"

	"cloud.google.com/go/firestore"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

// ScanAt reads one page like ScanChildren, starting at the first row whose ordered values
// are at, inclusive: Firestore's start_at on field values, with every row tied at those
// values included. at holds one value per order in scan.Orders. The document-id tie break
// stays implicit, as in a Python query positioned with start_at({field: value}), so
// DocumentIDDescending must follow the last order's direction. A page started this way
// resumes with GroupScan.AfterRow and ScanChildren.
func (t TenantReadTx) ScanAt(parent []string, scan GroupScan, at ...any) ([]ScanRow, error) {
	query, err := t.scanAtQuery(parent, scan, at)
	if err != nil {
		return nil, err
	}
	rows, err := t.tx.tx.Documents(query).GetAll()
	if err != nil {
		if status.Code(err) == codes.Aborted {
			return nil, scanContentionError{classify(err)}
		}
		return nil, classify(err)
	}
	result := make([]ScanRow, 0, len(rows))
	for _, row := range rows {
		_, path, _ := strings.Cut(row.Ref.Path, "/documents/")
		result = append(result, ScanRow{Path: path, Fields: row.Data(), UpdateTime: row.UpdateTime})
	}
	return result, nil
}

// ScanAtEach streams the page ScanAt reads to fn, as ScanChildrenEach does.
func (t TenantReadTx) ScanAtEach(parent []string, scan GroupScan, fn func(ScanRow) (bool, error), at ...any) error {
	query, err := t.scanAtQuery(parent, scan, at)
	if err != nil {
		return err
	}
	return t.tx.each(query, fn)
}

func (t TenantReadTx) scanAtQuery(parent []string, scan GroupScan, at []any) (firestore.Query, error) {
	if len(at) == 0 || len(at) != len(scan.Orders) || scan.StartPath != "" || scan.AfterPath != "" ||
		scan.DocumentIDDescending != scan.Orders[len(scan.Orders)-1].Descending {
		return firestore.Query{}, ErrPath
	}
	ref, err := Doc("users", t.tx.owner, parent...)
	if err != nil {
		return firestore.Query{}, err
	}
	client := t.tx.store.client
	// childScanQuery checks the page; its explicit document-id order would make the SDK
	// demand an id in the cursor, so the query itself is built here without it.
	if _, err = childScanQuery(client, ref, scan); err != nil {
		return firestore.Query{}, err
	}
	query := client.Doc(ref.path).Collection(scan.Collection).Query
	if !scan.FullDocument {
		query = query.Select(scan.Fields...)
	}
	for _, filter := range scan.Filters {
		query = query.Where(filter.Field, filter.Operator, filter.Value)
	}
	for _, order := range scan.Orders {
		direction := firestore.Asc
		if order.Descending {
			direction = firestore.Desc
		}
		query = query.OrderBy(order.Field, direction)
	}
	return query.StartAt(at...).Offset(scan.Offset).Limit(scan.Limit), nil
}
