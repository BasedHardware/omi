package docstore

import (
	"context"
	"strings"
	"time"

	"cloud.google.com/go/firestore"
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
	CreateTime time.Time // Only from GetMasked.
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
	return decodeSnapshots(snapshots, len(refs))
}

func decodeSnapshots(snapshots []*firestore.DocumentSnapshot, want int) ([]Snapshot, error) {
	if len(snapshots) != want {
		return nil, &CallError{Kind: KindRejected, Code: "UnexpectedSnapshotCount"}
	}
	result := make([]Snapshot, want)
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
	query, err := childScanQuery(r.client, parent, scan)
	if err != nil {
		return nil, err
	}
	rows, err := query.Documents(ctx).GetAll()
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
