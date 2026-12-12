package docstore

import (
	"context"

	"cloud.google.com/go/firestore"
)

// TenantReadTx is valid only inside ReadTenant. Paths are collection/id
// pairs below users/{tenant}. An empty path selects the tenant root.
type TenantReadTx struct {
	tx            *Tx
	countChildren func(Ref, string, ...Filter) (int64, error)
}

// tenantLive pins the owner while forwarding both liveness checks to Live.
type tenantLive struct {
	Live
	owner string
}

func (l tenantLive) Tenant() string { return l.owner }

// ReadTenant runs fn in the snapshot that allowed this tenant's fenced read.
func (s *Store) ReadTenant(ctx context.Context, live Live, fn func(TenantReadTx) error) error {
	owner := live.Tenant()
	return s.FencedRead(ctx, tenantLive{Live: live, owner: owner}, owner, func(tx *Tx) error {
		// Bind the aggregation to this read so callers cannot detach it from cancellation.
		count := func(parent Ref, collection string, filters ...Filter) (int64, error) {
			return tx.CountChildren(ctx, parent, collection, filters...)
		}
		return fn(TenantReadTx{tx: tx, countChildren: count})
	})
}

// Get reads a tenant document into dst, reporting false for an absent document.
func (t TenantReadTx) Get(path []string, dst any) (bool, error) {
	ref, err := Doc("users", t.tx.owner, path...)
	if err != nil {
		return false, err
	}
	return t.tx.Get(ref, dst)
}

// ScanChildren reads one page under a tenant-relative parent. Row paths
// retain their database-relative form for use with GroupScan.AfterRow.
func (t TenantReadTx) ScanChildren(parent []string, scan GroupScan) ([]ScanRow, error) {
	ref, err := Doc("users", t.tx.owner, parent...)
	if err != nil {
		return nil, err
	}
	return t.tx.ScanChildren(ref, scan)
}

// CountChildren counts documents matching every filter in a single direct
// subcollection of users/{tenant}, in the snapshot that passed the fence.
func (t TenantReadTx) CountChildren(subcollection string, filters ...Filter) (int64, error) {
	parent, err := Doc("users", t.tx.owner)
	if err != nil {
		return 0, err
	}
	return t.countChildren(parent, subcollection, filters...)
}

// GetMany reads a direct subcollection in the fenced snapshot. Accounting
// meters one read per distinct ID (including misses) in the single batch.
// Results follow ids, including duplicates. Missing documents are zero Snapshots.
func (t TenantReadTx) GetMany(collection string, ids []string) ([]Snapshot, error) {
	if !validSegment(collection) {
		return nil, ErrPath
	}
	if len(ids) == 0 {
		return []Snapshot{}, nil
	}
	positions := make(map[string]int, len(ids))
	docs := make([]*firestore.DocumentRef, 0, len(ids))
	for _, id := range ids {
		if _, seen := positions[id]; seen {
			continue
		}
		ref, err := Doc("users", t.tx.owner, collection, id)
		if err != nil {
			return nil, err
		}
		positions[id] = len(docs)
		docs = append(docs, t.tx.store.client.Doc(ref.path))
	}
	batch, err := t.tx.tx.GetAll(docs)
	if err != nil {
		return nil, classifyMarkerRead(err)
	}
	if len(batch) != len(docs) {
		return nil, &CallError{Kind: KindRejected, Code: "UnexpectedSnapshotCount"}
	}
	// Decode duplicate positions independently so callers can edit their maps.
	ordered := make([]*firestore.DocumentSnapshot, len(ids))
	for i, id := range ids {
		ordered[i] = batch[positions[id]]
	}
	return decodeSnapshots(ordered, len(ids))
}
