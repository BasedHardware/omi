package docstore

import (
	"context"
	"fmt"
	"strings"

	"cloud.google.com/go/firestore"
	firestorepb "cloud.google.com/go/firestore/apiv1/firestorepb"
)

// ReadGlobal reads one document that belongs to no account: an app catalog entry, an
// announcement, firmware metadata. It refuses a path under users/ or account_deletions/ with
// ErrPath before any call is made, so it can never be the unfenced way to a tenant's data.
// found is false, with no error, when the document is absent.
func (s *Store) ReadGlobal(ctx context.Context, ref Ref, dst any) (found bool, err error) {
	if tenantScoped(ref.path) {
		return false, fmt.Errorf("%w: a global read cannot address tenant data", ErrPath)
	}
	doc := s.client.Doc(ref.path)
	if doc == nil {
		return false, ErrPath
	}
	// GetAll represents a missing document as a snapshot, keeping absence distinct from an
	// RPC failure such as a missing database.
	snapshots, err := s.client.GetAll(ctx, []*firestore.DocumentRef{doc})
	if err != nil {
		return false, classifyMarkerRead(err)
	}
	if len(snapshots) != 1 || snapshots[0] == nil {
		return false, &CallError{Kind: KindRejected, Code: "UnexpectedSnapshotCount"}
	}
	if !snapshots[0].Exists() {
		return false, nil
	}
	if err := snapshots[0].DataTo(dst); err != nil {
		return false, &CallError{Kind: KindRejected, Code: "Undecodable"}
	}
	return true, nil
}

// ScanGlobal reads one bounded, projected page of a root collection that belongs to no
// account. It keeps ScanCollection's bounds (a limit of 1 to 500 and a projection are
// required; ties are ordered by document path) and adds the refusals a caller outside the
// maintenance jobs needs: the collection may not be users or account_deletions, and a cursor
// must name a document of the scanned collection. It never runs a collection-group query,
// which would reach collections nested under a tenant.
func (s *Store) ScanGlobal(ctx context.Context, scan GroupScan) ([]ScanRow, error) {
	if tenantScoped(scan.Collection) {
		return nil, fmt.Errorf("%w: a global scan cannot address tenant data", ErrPath)
	}
	if scan.AfterPath == "" && len(scan.After) != 0 {
		return nil, ErrPath
	}
	if scan.AfterPath != "" {
		collection, id, ok := strings.Cut(scan.AfterPath, "/")
		if !ok || collection != scan.Collection || id == "" || strings.Contains(id, "/") {
			return nil, fmt.Errorf("%w: a cursor names a document of the scanned collection", ErrPath)
		}
	}
	return s.scanProjected(ctx, scan, false)
}

// ScanGlobalChildren reads one bounded, projected page of a collection directly under a
// document that belongs to no account, such as trends/{id}/topics. scan.Collection is the
// child collection's id. It keeps ScanGlobal's bounds and refusals: the parent may not be, or
// be under, users or account_deletions, and a cursor must name a document of the scanned
// collection.
func (s *Store) ScanGlobalChildren(ctx context.Context, parent Ref, scan GroupScan) ([]ScanRow, error) {
	if parent.path == "" || tenantScoped(parent.path) {
		return nil, fmt.Errorf("%w: a global scan cannot address tenant data", ErrPath)
	}
	if scan.Limit <= 0 || scan.Limit > 500 || len(scan.Fields) == 0 ||
		scan.Collection == "" || strings.Contains(scan.Collection, "/") || scan.Collection == "." || scan.Collection == ".." {
		return nil, ErrPath
	}
	collection := s.client.Doc(parent.path).Collection(scan.Collection)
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
		cursor := s.client.Doc(scan.AfterPath)
		if cursor == nil || cursor.Parent.Path != collection.Path || len(scan.After) != len(scan.Orders) {
			return nil, fmt.Errorf("%w: a cursor names a document of the scanned collection", ErrPath)
		}
		query = query.StartAfter(append(append([]any(nil), scan.After...), cursor)...)
	}
	rows, err := query.Limit(scan.Limit).Documents(ctx).GetAll()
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

// CountGlobalChildren counts the documents of a collection directly under a document that
// belongs to no account, such as plugins/{id}/usage_history, that match every filter. It runs
// one aggregation query and transfers no document: Firestore bills one read per batch of up
// to 1000 matched index entries. The parent may not be, or be under, users or
// account_deletions.
func (s *Store) CountGlobalChildren(ctx context.Context, parent Ref, collection string, filters ...Filter) (int64, error) {
	if parent.path == "" || tenantScoped(parent.path) {
		return 0, fmt.Errorf("%w: a global count cannot address tenant data", ErrPath)
	}
	if collection == "" || strings.Contains(collection, "/") || collection == "." || collection == ".." {
		return 0, ErrPath
	}
	query := s.client.Doc(parent.path).Collection(collection).Query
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

// tenantScoped reports whether a document or collection path is, or is under, a root
// collection that holds one account's data (users) or decides whether an account may be read
// at all (account_deletions). Nothing in this file can address them: a tenant document is
// read through FencedRead, which checks the owner's deletion marker first, and the marker
// itself through ReadDeletionMarker.
func tenantScoped(path string) bool {
	root, _, _ := strings.Cut(path, "/")
	return root == "users" || root == MarkerCollection
}
