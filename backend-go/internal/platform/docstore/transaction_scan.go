package docstore

import (
	"errors"
	"slices"
	"strings"

	"cloud.google.com/go/firestore"
	"google.golang.org/api/iterator"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

// ExistingChildren returns the named documents that exist in a single
// owner's child collection. Unlike point reads, a sparse page pays for
// matches (at least one read per query), not every missing ID.
func (t *Tx) ExistingChildren(parent Ref, collection string, refs []Ref) (map[Ref]map[string]any, error) {
	if !validSegment(collection) || len(refs) == 0 || len(refs) > maxPageRows {
		return nil, ErrPath
	}
	prefix := parent.path + "/" + collection + "/"
	found := make(map[Ref]map[string]any)
	for batch := range slices.Chunk(refs, 30) { // Firestore's IN disjunction limit.
		values := make([]*firestore.DocumentRef, 0, len(batch))
		for _, ref := range batch {
			if id, ok := strings.CutPrefix(ref.path, prefix); !ok || !validSegment(id) {
				return nil, ErrPath
			}
			values = append(values, t.store.client.Doc(ref.path))
		}
		rows, err := t.ScanChildren(parent, GroupScan{
			Collection: collection, FullDocument: true, Limit: len(batch),
			Filters: []Filter{{Field: firestore.DocumentID, Operator: "in", Value: values}},
		})
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			found[Ref{path: row.Path}] = row.Fields
		}
	}
	return found, nil
}

// ScanChildren reads one bounded page from a direct child collection
// of users/{uid} or one of its descendant documents. The parent must belong to
// the fenced owner. Call before writing. To resume a page, pass the ordered
// field values in After and the last row's relative path in AfterPath.
func (t *Tx) ScanChildren(parent Ref, scan GroupScan) ([]ScanRow, error) {
	root, rest, _ := strings.Cut(parent.path, "/")
	owner, _, _ := strings.Cut(rest, "/")
	if root != "users" || owner == "" {
		return nil, ErrPath
	}
	if owner != t.owner {
		return nil, ErrOwnerMismatch
	}
	query, err := childScanQuery(t.store.client, parent, scan)
	if err != nil {
		return nil, err
	}
	rows, err := t.tx.Documents(query).GetAll()
	t.reads += max(1, len(rows)) // A query without a row costs one read.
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
		result = append(result, ScanRow{Path: path, Fields: row.Data(), UpdateTime: row.UpdateTime})
	}
	return result, nil
}

// ScanChildrenEach streams the page ScanChildren reads to fn in order and stops the query at
// the first row fn stops at or fails on. Rows past it are never received, as Python's streamed
// query that stops there; fn's error is returned as it is.
func (t *Tx) ScanChildrenEach(parent Ref, scan GroupScan, fn func(ScanRow) (bool, error)) error {
	root, rest, _ := strings.Cut(parent.path, "/")
	owner, _, _ := strings.Cut(rest, "/")
	if root != "users" || owner == "" {
		return ErrPath
	}
	if owner != t.owner {
		return ErrOwnerMismatch
	}
	query, err := childScanQuery(t.store.client, parent, scan)
	if err != nil {
		return err
	}
	return t.each(query, fn)
}

// each streams query's rows to fn until fn stops, fails, or the rows end.
func (t *Tx) each(query firestore.Query, fn func(ScanRow) (bool, error)) error {
	return t.eachDocument(query, func(row *firestore.DocumentSnapshot) (bool, error) {
		_, path, _ := strings.Cut(row.Ref.Path, "/documents/")
		return fn(ScanRow{Path: path, Fields: row.Data(), UpdateTime: row.UpdateTime})
	})
}

func (t *Tx) eachDocument(query firestore.Query, fn func(*firestore.DocumentSnapshot) (bool, error)) error {
	it := t.tx.Documents(query)
	defer it.Stop()
	before := t.reads
	defer func() { t.reads = max(t.reads, before+1) }()
	for {
		row, err := it.Next()
		if errors.Is(err, iterator.Done) {
			return nil
		}
		if err != nil {
			if status.Code(err) == codes.Aborted {
				return scanContentionError{classify(err)}
			}
			return classify(err)
		}
		t.reads++
		if stop, err := fn(row); stop || err != nil {
			return err
		}
	}
}

func childScanQuery(client *firestore.Client, parent Ref, scan GroupScan) (firestore.Query, error) {
	doc := client.Doc(parent.path)
	if doc == nil || !scan.validPage() || scan.FullDocument == (len(scan.Fields) > 0) ||
		scan.Collection == "" || strings.Contains(scan.Collection, "/") || scan.Collection == "." || scan.Collection == ".." {
		return firestore.Query{}, ErrPath
	}
	collection := doc.Collection(scan.Collection)
	query := collection.Query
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
	query = scan.orderPage(query)
	if scan.StartPath != "" {
		start := client.Doc(scan.StartPath)
		if start == nil || start.Parent.Path != collection.Path || len(scan.Orders) != 0 ||
			scan.DocumentIDDescending || scan.Offset != 0 || scan.AfterPath != "" {
			return firestore.Query{}, ErrPath
		}
		query = query.StartAt(start)
	}
	if scan.AfterPath != "" {
		cursor := client.Doc(scan.AfterPath)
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

// AfterRow returns a copy resumed after row, replacing any initial offset
// or inclusive start. The projection must include every ordered field.
func (s GroupScan) AfterRow(row ScanRow) (GroupScan, error) {
	if row.Path == "" {
		return GroupScan{}, ErrPath
	}
	s.StartPath, s.Offset = "", 0
	s.AfterPath = row.Path
	s.After = make([]any, len(s.Orders))
	for i, order := range s.Orders {
		var value any = row.Fields
		for part := range strings.SplitSeq(order.Field, ".") {
			fields, ok := value.(map[string]any)
			if !ok {
				return GroupScan{}, ErrPath
			}
			var found bool
			value, found = fields[part]
			if !found {
				return GroupScan{}, ErrPath
			}
		}
		s.After[i] = value
	}
	return s, nil
}
