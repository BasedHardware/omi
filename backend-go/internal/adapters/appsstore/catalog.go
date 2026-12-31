package appsstore

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// scan reads every app that matches the filters, projected to the list fields, in document
// id order, a bounded page at a time.
func (s *Store) scan(ctx context.Context, filters []docstore.Filter) ([]map[string]any, error) {
	var records []map[string]any
	after := ""
	for {
		rows, err := s.docs.ScanGlobal(ctx, docstore.GroupScan{
			Collection: appsCollection, Filters: filters, Fields: appscatalog.ListFields(), AfterPath: after, Limit: scanPage,
		})
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			if id, ok := row.Fields["id"].(string); !ok || row.Path != appsCollection+"/"+id {
				continue
			}
			records = append(records, row.Fields)
		}
		if len(rows) < scanPage {
			return records, nil
		}
		after = rows[len(rows)-1].Path
	}
}

// ByID reads one app with its detail fields. The catalog belongs to no account, so this is a
// global read: one document, no transaction. The viewer's own deletion fence is the shell's
// gate, which every route that calls this declares.
func (s *Store) ByID(ctx context.Context, call apix.Call, id string) (appscatalog.App, bool, error) {
	if err := call.Err(); err != nil {
		return appscatalog.App{}, false, err
	}
	ref, err := docstore.Doc(appsCollection, id)
	if errors.Is(err, docstore.ErrPath) {
		return appscatalog.App{}, false, nil
	}
	if err != nil {
		return appscatalog.App{}, false, err
	}
	var fields map[string]any
	found, err := s.docs.ReadGlobal(ctx, ref, &fields)
	if err != nil || !found {
		return appscatalog.App{}, false, err
	}
	app, ok := appscatalog.BuildApp(appscatalog.Redact(fields))
	return app, ok, nil
}

// ByIDs reads the named apps that exist in bounded batches of up to 100 refs.
func (s *Store) ByIDs(ctx context.Context, call apix.Call, ids []string) ([]appscatalog.App, error) {
	if err := call.Err(); err != nil {
		return nil, err
	}
	refs := make([]docstore.Ref, 0, len(ids))
	requested := make([]string, 0, len(ids))
	seen := make(map[string]bool, len(ids))
	for _, id := range ids {
		if seen[id] {
			continue
		}
		seen[id] = true
		ref, err := docstore.Doc(appsCollection, id)
		if err != nil {
			continue
		}
		refs = append(refs, ref)
		requested = append(requested, id)
	}
	snapshots, err := s.docs.ReadGlobals(ctx, refs)
	if err != nil {
		return nil, err
	}
	records := make([]map[string]any, 0, len(snapshots))
	for i, snap := range snapshots {
		if !snap.Exists {
			continue
		}
		if storedID, ok := snap.Fields["id"].(string); !ok || storedID != requested[i] {
			continue
		}
		records = append(records, appscatalog.Redact(snap.Fields))
	}
	return build(records), nil
}
