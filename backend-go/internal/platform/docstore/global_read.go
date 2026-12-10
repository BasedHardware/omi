package docstore

import (
	"context"
	"fmt"
	"strings"

	"cloud.google.com/go/firestore"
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

// tenantScoped reports whether a document or collection path is, or is under, a root
// collection that holds one account's data (users) or decides whether an account may be read
// at all (account_deletions). Nothing in this file can address them: a tenant document is
// read through FencedRead, which checks the owner's deletion marker first, and the marker
// itself through ReadDeletionMarker.
func tenantScoped(path string) bool {
	root, _, _ := strings.Cut(path, "/")
	return root == "users" || root == MarkerCollection
}
