package docstore

import (
	"context"
	"strings"

	"cloud.google.com/go/firestore"
)

// ReadTenantRoot reads the named fields from users/{live.Tenant()} in one
// projected lookup. It does not check the deletion marker and must never
// authorize a write or an external effect.
func (s *Store) ReadTenantRoot(ctx context.Context, live Live, mask []string, dst any) (bool, error) {
	owner := live.Tenant()
	if len(mask) == 0 || owner == "" || strings.Contains(owner, "/") || owner == "." || owner == ".." {
		return false, ErrPath
	}
	if err := live.Err(); err != nil {
		return false, err
	}
	users := s.client.Collection("users")
	results, err := users.Select(mask...).Where(firestore.DocumentID, "==", users.Doc(owner)).Limit(1).Documents(ctx).GetAll()
	if err != nil {
		return false, classifyMarkerRead(err)
	}
	if err := live.Err(); err != nil {
		return false, err
	}
	if len(results) == 0 {
		return false, nil
	}
	if err := results[0].DataTo(dst); err != nil {
		return false, &CallError{Kind: KindRejected, Code: "Undecodable"}
	}
	return true, nil
}

// ScanTenantChildrenUnfenced reads one projected page of users/{live.Tenant()}/{scan.Collection},
// ordered by document id. It has no deletion fence of its own: it does not read the
// account's deletion marker. Contract: every route whose unit reaches this read must
// declare Policy.Deletion == apix.GateEnforced, so the shell's deletion gate has admitted
// the caller first (checked by cmd/apid TestUnfencedReadsSitBehindTheDeletionGate). It
// must never authorize a write or an external effect. A cursor must name a document of
// the scanned collection.
func (s *Store) ScanTenantChildrenUnfenced(ctx context.Context, live Live, scan GroupScan) ([]ScanRow, error) {
	owner := live.Tenant()
	parent, err := Doc("users", owner)
	if err != nil || scan.Limit <= 0 || scan.Limit > 500 || len(scan.Fields) == 0 || !validSegment(scan.Collection) ||
		len(scan.Filters) != 0 || len(scan.Orders) != 0 || len(scan.After) != 0 || scan.Offset != 0 || scan.DocumentIDDescending || scan.FullDocument || scan.StartPath != "" {
		return nil, ErrPath
	}
	if err = live.Err(); err != nil {
		return nil, err
	}
	collection := s.client.Doc(parent.path).Collection(scan.Collection)
	query := collection.Select(scan.Fields...).OrderBy(firestore.DocumentID, firestore.Asc)
	if scan.AfterPath != "" {
		cursor := s.client.Doc(scan.AfterPath)
		if cursor == nil || cursor.Parent.Path != collection.Path {
			return nil, ErrPath
		}
		query = query.StartAfter(cursor)
	}
	rows, err := query.Limit(scan.Limit).Documents(ctx).GetAll()
	if err != nil {
		return nil, classify(err)
	}
	if err = live.Err(); err != nil {
		return nil, err
	}
	result := make([]ScanRow, 0, len(rows))
	for _, row := range rows {
		_, path, _ := strings.Cut(row.Ref.Path, "/documents/")
		result = append(result, ScanRow{Path: path, Fields: row.Data(), UpdateTime: row.UpdateTime})
	}
	return result, nil
}

// ScanTenantRangeUnfenced reads full documents of users/{live.Tenant()}/{collection}
// whose ids lie in [from, until), ascending, one page of at most limit rows after the
// optional id after. Like ScanTenantChildrenUnfenced it has no deletion fence of its own:
// every route whose unit reaches this read must declare Policy.Deletion ==
// apix.GateEnforced (cmd/apid TestUnfencedReadsSitBehindTheDeletionGate). It must never
// authorize a write or an external effect.
func (s *Store) ScanTenantRangeUnfenced(ctx context.Context, live Live, collection, from, until, after string, limit int) ([]ScanRow, error) {
	parent, err := Doc("users", live.Tenant())
	if err != nil || limit <= 0 || limit > 500 || !validSegment(collection) || !validSegment(from) || !validSegment(until) ||
		from >= until || after != "" && (!validSegment(after) || after < from || after >= until) {
		return nil, ErrPath
	}
	if err = live.Err(); err != nil {
		return nil, err
	}
	children := s.client.Doc(parent.path).Collection(collection)
	query := children.Where(firestore.DocumentID, ">=", children.Doc(from)).Where(firestore.DocumentID, "<", children.Doc(until)).
		OrderBy(firestore.DocumentID, firestore.Asc)
	if after != "" {
		query = query.StartAfter(children.Doc(after))
	}
	rows, err := query.Limit(limit).Documents(ctx).GetAll()
	if err != nil {
		return nil, classify(err)
	}
	if err = live.Err(); err != nil {
		return nil, err
	}
	result := make([]ScanRow, 0, len(rows))
	for _, row := range rows {
		_, path, _ := strings.Cut(row.Ref.Path, "/documents/")
		result = append(result, ScanRow{Path: path, Fields: row.Data(), UpdateTime: row.UpdateTime})
	}
	return result, nil
}
