package docstore

import (
	"context"
	"strings"
	"time"

	"cloud.google.com/go/firestore"
	firestorepb "cloud.google.com/go/firestore/apiv1/firestorepb"
)

// Reader exposes non-transactional Firestore reads. It is safe for concurrent use.
type Reader struct {
	client *firestore.Client
	count  func(op string)
}

// ReaderOption configures an OpenReader call.
type ReaderOption struct{ count func(op string) }

// WithReadCounter records each read attempt, including empty results and failures.
// The callback may run concurrently and receives only the operation name:
// lookup, scan_children, count, or read_deletion_marker.
func WithReadCounter(count func(op string)) ReaderOption {
	return ReaderOption{count: count}
}

// OpenReader connects to the configured database and exposes only read operations.
func OpenReader(ctx context.Context, cfg Config, opts ...ReaderOption) (*Reader, error) {
	store, err := Open(ctx, cfg)
	if err != nil {
		return nil, err
	}
	reader := &Reader{client: store.client}
	for _, opt := range opts {
		reader.count = opt.count
	}
	return reader, nil
}

// Close releases the connection.
func (r *Reader) Close() error {
	return (&Store{client: r.client}).Close()
}

// Snapshot is the state read for a document. Absent documents have nil Fields
// and a zero UpdateTime.
type Snapshot struct {
	Exists     bool
	Fields     map[string]any
	UpdateTime time.Time
}

// Lookup reads 1–100 documents in input order in a single non-transactional batch.
// An RPC failure is distinct from a successful read of an absent document.
func (r *Reader) Lookup(ctx context.Context, refs []Ref) ([]Snapshot, error) {
	r.recordRead("lookup")
	return r.lookup(ctx, refs)
}

func (r *Reader) recordRead(op string) {
	if r.count != nil {
		r.count(op)
	}
}

func (r *Reader) lookup(ctx context.Context, refs []Ref) ([]Snapshot, error) {
	if len(refs) == 0 || len(refs) > 100 {
		return nil, ErrPath
	}
	docs := make([]*firestore.DocumentRef, len(refs))
	for i, ref := range refs {
		docs[i] = r.client.Doc(ref.path)
		if docs[i] == nil {
			return nil, ErrPath
		}
	}
	snapshots, err := r.client.GetAll(ctx, docs)
	if err != nil {
		return nil, classifyMarkerRead(err)
	}
	result := make([]Snapshot, len(refs))
	if len(snapshots) != len(refs) {
		return nil, &CallError{Kind: KindRejected, Code: "UnexpectedSnapshotCount"}
	}
	for i, snapshot := range snapshots {
		if snapshot == nil {
			return nil, &CallError{Kind: KindRejected, Code: "UnexpectedSnapshotCount"}
		}
		if snapshot.Exists() {
			var fields map[string]any
			if err := snapshot.DataTo(&fields); err != nil {
				return nil, &CallError{Kind: KindRejected, Code: "Undecodable"}
			}
			result[i] = Snapshot{Exists: true, Fields: fields, UpdateTime: snapshot.UpdateTime}
		}
	}
	return result, nil
}

// ScanChildren reads one bounded, projected page under users/{uid} or one of its descendants.
// Cursors use the ordered field values and the relative path returned in ScanRow.Path.
func (r *Reader) ScanChildren(ctx context.Context, parent Ref, scan GroupScan) ([]ScanRow, error) {
	r.recordRead("scan_children")
	if !strings.HasPrefix(parent.path, "users/") {
		return nil, ErrPath
	}
	doc := r.client.Doc(parent.path)
	// Apply the same bounds as Store.scanProjected to this parent-scoped query.
	if doc == nil || scan.Limit <= 0 || scan.Limit > 500 || len(scan.Fields) == 0 ||
		scan.Collection == "" || strings.Contains(scan.Collection, "/") || scan.Collection == "." || scan.Collection == ".." {
		return nil, ErrPath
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
	if scan.AfterPath == "" && len(scan.After) != 0 {
		return nil, ErrPath
	}
	if scan.AfterPath != "" {
		cursor := r.client.Doc(scan.AfterPath)
		if cursor == nil || cursor.Parent.Path != collection.Path || len(scan.After) != len(scan.Orders) {
			return nil, ErrPath
		}
		values := append(append([]any(nil), scan.After...), cursor)
		query = query.StartAfter(values...)
	}
	rows, err := query.Limit(scan.Limit).Documents(ctx).GetAll()
	if err != nil {
		return nil, classify(err)
	}
	result := make([]ScanRow, 0, len(rows))
	for _, row := range rows {
		_, path, _ := strings.Cut(row.Ref.Path, "/documents/")
		result = append(result, ScanRow{Path: path, Fields: row.Data()})
	}
	return result, nil
}

// ReadDeletionMarker reads the tenant's deletion marker. A nil map with no error
// means Firestore reported that the marker document is absent.
func (r *Reader) ReadDeletionMarker(ctx context.Context, tenant string) (map[string]any, error) {
	r.recordRead("read_deletion_marker")
	ref, err := Doc(MarkerCollection, tenant)
	if err != nil {
		return nil, err
	}
	snapshots, err := r.lookup(ctx, []Ref{ref})
	if err != nil {
		return nil, err
	}
	return snapshots[0].Fields, nil
}

// Count counts the documents of a root collection that match every filter, with one
// aggregation query and no document transfer. Firestore bills one read per batch of up to
// 1000 matched index entries.
func (r *Reader) Count(ctx context.Context, collection string, filters ...Filter) (int64, error) {
	r.recordRead("count")
	if collection == "" || strings.Contains(collection, "/") || collection == "." || collection == ".." {
		return 0, ErrPath
	}
	query := r.client.Collection(collection).Query
	for _, filter := range filters {
		query = query.Where(filter.Field, filter.Operator, filter.Value)
	}
	result, err := query.NewAggregationQuery().WithCount("count").Get(ctx)
	if err != nil {
		return 0, classify(err)
	}
	value, ok := result["count"].(*firestorepb.Value)
	if !ok {
		return 0, &CallError{Kind: KindRejected, Code: "Undecodable"}
	}
	return value.GetIntegerValue(), nil
}
