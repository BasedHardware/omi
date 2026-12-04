package docstore

import (
	"strings"

	"cloud.google.com/go/firestore"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

type txScanScope struct {
	owner string
	count func(op string)
}

// bindScanOwner gives each fenced attempt its own scan scope while reusing the
// underlying Firestore client.
func (t *Tx) bindScanOwner(owner string) {
	t.store = &Store{client: t.store.client, scan: txScanScope{owner: owner}}
}

// SetScanReadCounter installs an optional counter for this transaction attempt.
// Install it inside the Fenced callback so it is also set on retries. It receives
// "scan_children" once per call, including empty results and rejected calls.
func (t *Tx) SetScanReadCounter(count func(op string)) {
	t.store.scan.count = count
}

// ScanChildren reads one bounded, projected page from a direct child collection
// of users/{uid} or one of its descendant documents. The parent must belong to
// the fenced owner. Call before writing. To resume a page, pass the ordered
// field values in After and the last row's relative path in AfterPath.
func (t *Tx) ScanChildren(parent Ref, scan GroupScan) ([]ScanRow, error) {
	if t.store.scan.count != nil {
		t.store.scan.count("scan_children")
	}
	root, rest, _ := strings.Cut(parent.path, "/")
	owner, _, _ := strings.Cut(rest, "/")
	if root != "users" || owner == "" {
		return nil, ErrPath
	}
	if owner != t.store.scan.owner {
		return nil, ErrOwnerMismatch
	}
	query, err := t.childScanQuery(parent, scan)
	if err != nil {
		return nil, err
	}
	rows, err := t.tx.Documents(query).GetAll()
	if err != nil {
		if status.Code(err) == codes.Aborted {
			// Keep the classified error and the status Firestore needs to retry.
			return nil, scanContentionError{classify(err)}
		}
		return nil, classify(err)
	}
	result := make([]ScanRow, 0, len(rows))
	for _, row := range rows {
		_, path, _ := strings.Cut(row.Ref.Path, "/documents/")
		result = append(result, ScanRow{Path: path, Fields: row.Data()})
	}
	return result, nil
}

func (t *Tx) childScanQuery(parent Ref, scan GroupScan) (firestore.Query, error) {
	doc := t.store.client.Doc(parent.path)
	if doc == nil || scan.Limit <= 0 || scan.Limit > 500 || len(scan.Fields) == 0 ||
		scan.Collection == "" || strings.Contains(scan.Collection, "/") || scan.Collection == "." || scan.Collection == ".." {
		return firestore.Query{}, ErrPath
	}
	collection := doc.Collection(scan.Collection)
	query := collection.Select(scan.Fields...)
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
	query = query.OrderBy(firestore.DocumentID, firestore.Asc)
	if scan.AfterPath != "" {
		cursor := t.store.client.Doc(scan.AfterPath)
		if cursor == nil || cursor.Parent.Path != collection.Path || len(scan.After) != len(scan.Orders) {
			return firestore.Query{}, ErrPath
		}
		values := append(append([]any(nil), scan.After...), cursor)
		query = query.StartAfter(values...)
	}
	return query.Limit(scan.Limit), nil
}

// Only the classified error is kept, so the SDK can retry without exposing the
// original Firestore status message to the caller.
type scanContentionError struct{ error }

func (e scanContentionError) Unwrap() error { return e.error }

func (e scanContentionError) GRPCStatus() *status.Status {
	return status.New(codes.Aborted, e.Error())
}
