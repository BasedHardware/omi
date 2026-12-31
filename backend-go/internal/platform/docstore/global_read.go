package docstore

import (
	"context"
	"fmt"
	"strings"

	"cloud.google.com/go/firestore"
	firestorepb "cloud.google.com/go/firestore/apiv1/firestorepb"
)

// ReadGlobal reads one document that belongs to no account: an app catalog entry, an
// announcement, firmware metadata. It refuses any root outside globalReadable with
// ErrPath before any call is made, so it can never be the unfenced way to a tenant's data.
// found is false, with no error, when the document is absent.
func (s *Store) ReadGlobal(ctx context.Context, ref Ref, dst any) (found bool, err error) {
	if !globalReadable(ref.path) {
		return false, &GlobalPathError{}
	}
	return s.readDocument(ctx, ref, dst)
}

// ReadGlobals reads globally readable documents in bounded batches of up to 100 refs.
func (s *Store) ReadGlobals(ctx context.Context, refs []Ref) ([]Snapshot, error) {
	if len(refs) == 0 {
		return nil, nil
	}
	for _, ref := range refs {
		if !globalReadable(ref.path) {
			return nil, &GlobalPathError{}
		}
	}
	out := make([]Snapshot, 0, len(refs))
	for start := 0; start < len(refs); start += 100 {
		chunk := refs[start:min(start+100, len(refs))]
		docs, err := s.docRefs(chunk)
		if err != nil {
			return nil, err
		}
		snaps, err := s.getAllSnapshots(ctx, docs)
		if err != nil {
			return nil, err
		}
		out = append(out, snaps...)
	}
	return out, nil
}

// ReadDeletionMarkers reads up to 100 account_deletions/{tenant} markers per RPC.
// An absent marker maps to nil. Invalid tenant IDs or RPC errors fail the batch.
func (s *Store) ReadDeletionMarkers(ctx context.Context, tenants []string) (map[string]map[string]any, error) {
	if len(tenants) == 0 {
		return map[string]map[string]any{}, nil
	}
	unique := dedupeTenants(tenants)
	out := make(map[string]map[string]any, len(unique))
	for start := 0; start < len(unique); start += 100 {
		chunk := unique[start:min(start+100, len(unique))]
		docs, err := s.markerDocRefs(chunk)
		if err != nil {
			return nil, err
		}
		snaps, err := s.getAllSnapshots(ctx, docs)
		if err != nil {
			return nil, err
		}
		for i, snap := range snaps {
			if snap.Exists {
				out[chunk[i]] = snap.Fields
			} else {
				out[chunk[i]] = nil
			}
		}
	}
	return out, nil
}

func dedupeTenants(tenants []string) []string {
	unique := make([]string, 0, len(tenants))
	seen := make(map[string]bool, len(tenants))
	for _, tenant := range tenants {
		if !seen[tenant] {
			seen[tenant] = true
			unique = append(unique, tenant)
		}
	}
	return unique
}

func (s *Store) docRefs(refs []Ref) ([]*firestore.DocumentRef, error) {
	docs := make([]*firestore.DocumentRef, len(refs))
	for i, ref := range refs {
		doc := s.client.Doc(ref.path)
		if doc == nil {
			return nil, ErrPath
		}
		docs[i] = doc
	}
	return docs, nil
}

func (s *Store) markerDocRefs(tenants []string) ([]*firestore.DocumentRef, error) {
	docs := make([]*firestore.DocumentRef, len(tenants))
	for i, tenant := range tenants {
		ref, err := Doc(MarkerCollection, tenant)
		if err != nil {
			return nil, err
		}
		docs[i] = s.client.Doc(ref.path)
	}
	return docs, nil
}

func (s *Store) getAllSnapshots(ctx context.Context, docs []*firestore.DocumentRef) ([]Snapshot, error) {
	snapshots, err := s.client.GetAll(ctx, docs)
	if err != nil {
		return nil, classifyMarkerRead(err)
	}
	if len(snapshots) != len(docs) {
		return nil, &CallError{Kind: KindRejected, Code: "UnexpectedSnapshotCount"}
	}
	out := make([]Snapshot, len(snapshots))
	for i, snap := range snapshots {
		if snap == nil || !snap.Exists() {
			continue
		}
		var fields map[string]any
		if err := snap.DataTo(&fields); err != nil {
			return nil, &CallError{Kind: KindRejected, Code: "Undecodable"}
		}
		out[i] = Snapshot{Exists: true, Fields: fields, UpdateTime: snap.UpdateTime}
	}
	return out, nil
}

func (s *Store) readDocument(ctx context.Context, ref Ref, dst any) (bool, error) {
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
// maintenance jobs needs: the collection must be globally readable, and a cursor
// must name a document of the scanned collection. It never runs a collection-group query,
// which would reach collections nested under a tenant.
func (s *Store) ScanGlobal(ctx context.Context, scan GroupScan) ([]ScanRow, error) {
	if !globalReadable(scan.Collection) {
		return nil, &GlobalPathError{}
	}
	return s.scanRootPage(ctx, scan)
}

// TelemetryDay reads only a fleet summary, never a caller-selected root or child.
func (s *Store) TelemetryDay(ctx context.Context, day string) (map[string]any, bool, error) {
	ref, err := Doc("client_telemetry_days", day)
	if err != nil {
		return nil, false, err
	}
	var data map[string]any
	found, err := s.readDocument(ctx, ref, &data)
	return data, found, err
}

// TelemetryDayShards limits the projection and equality query to one fleet day.
func (s *Store) TelemetryDayShards(ctx context.Context, day string) ([]ScanRow, error) {
	return s.scanRootPage(ctx, GroupScan{
		Collection: "client_telemetry_day_shards", Limit: 500,
		Filters: []Filter{{Field: "day", Operator: "==", Value: day}},
		Fields:  []string{"day", "shard_id", "series", "voice"},
	})
}

// DesktopReleases projects only legacy feed fields without opening other
// documents or subcollections to global reads.
func (s *Store) DesktopReleases(ctx context.Context, limit int, after ScanRow) ([]ScanRow, error) {
	scan := GroupScan{
		Collection: "desktop_releases", Limit: limit, DocumentIDDescending: true,
		Orders: []ScanOrder{{Field: "build_number", Descending: true}},
		Fields: []string{"version", "build_number", "download_url", "manual_download_url", "ed_signature",
			"published_at", "changelog", "is_live", "is_critical", "channel"},
	}
	if after.Path != "" {
		var err error
		scan, err = scan.AfterRow(after)
		if err != nil {
			return nil, err
		}
	}
	return s.scanRootPage(ctx, scan)
}

func (s *Store) scanRootPage(ctx context.Context, scan GroupScan) ([]ScanRow, error) {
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
// child collection's id. It keeps ScanGlobal's bounds and refusals: the parent must have a globally
// readable root, and a cursor must name a document of that collection.
func (s *Store) ScanGlobalChildren(ctx context.Context, parent Ref, scan GroupScan) ([]ScanRow, error) {
	if !globalTreeReadable(parent.path) {
		return nil, &GlobalPathError{}
	}
	if scan.FullDocument || scan.Limit > 500 {
		return nil, ErrPath
	}
	query, err := childScanQuery(s.client, parent, scan)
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

// CountGlobalChildren counts the documents of a collection directly under a document that
// belongs to no account, such as plugins/{id}/usage_history, that match every filter. It runs
// one aggregation query and transfers no document: Firestore bills one read per batch of up
// to 1000 scanned index entries. The parent must have a globally readable root.
func (s *Store) CountGlobalChildren(ctx context.Context, parent Ref, collection string, filters ...Filter) (int64, error) {
	if !globalTreeReadable(parent.path) {
		return 0, &GlobalPathError{}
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

// GlobalPathError identifies an unapproved root without disclosing the supplied path.
type GlobalPathError struct{}

func (*GlobalPathError) Error() string { return "docstore: root is not globally readable" }
func (*GlobalPathError) Unwrap() error { return ErrPath }

// Keep this separate from globalTransactional. Some transaction roots also
// contain account records and must never be exposed by unfenced scans.
func globalReadable(path string) bool {
	// Fleet summaries and operator classifications have no readable children.
	// Only the product document contains public CSAT configuration.
	root, id, _ := strings.Cut(path, "/")
	switch root {
	case "dream_control":
		return id == "global"
	case "csat_config":
		return id == "product"
	case "client_telemetry_channel_roster":
		return !strings.Contains(id, "/")
	}
	return globalTreeReadable(path)
}

// globalTreeReadable also permits child collections under these roots.
func globalTreeReadable(path string) bool {
	root, _, _ := strings.Cut(path, "/")
	switch root {
	case "catalog", "announcements", "plugins", "plugins_data", "trends", "omi_flags", "omi_flags_meta",
		"desktop_update_channels", "desktop_release_manifests",
		"desktop_preview_pointers", "desktop_preview_manifests", "desktop_update_policy":
		return true
	default:
		return false
	}
}
