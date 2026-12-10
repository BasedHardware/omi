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
		rows, err := s.docs.ScanCollection(ctx, docstore.GroupScan{
			Collection: appsCollection, Filters: filters, Fields: appscatalog.ListFields(), AfterPath: after, Limit: scanPage,
		})
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			records = append(records, row.Fields)
		}
		if len(rows) < scanPage {
			return records, nil
		}
		after = rows[len(rows)-1].Path
	}
}

// ByID reads one app with its detail fields, inside the viewer's deletion fence.
func (s *Store) ByID(ctx context.Context, call apix.Call, id string) (appscatalog.App, bool, error) {
	ref, err := docstore.Doc(appsCollection, id)
	if errors.Is(err, docstore.ErrPath) {
		return appscatalog.App{}, false, nil
	}
	if err != nil {
		return appscatalog.App{}, false, err
	}
	var fields map[string]any
	var exists bool
	err = s.docs.FencedRead(ctx, call, call.Tenant(), func(tx *docstore.Tx) error {
		var readErr error
		fields, exists = nil, false
		exists, readErr = tx.Get(ref, &fields)
		return readErr
	})
	if err != nil || !exists {
		return appscatalog.App{}, false, err
	}
	app, ok := appscatalog.BuildApp(appscatalog.Redact(fields))
	return app, ok, nil
}

// ByIDs reads the named apps that exist, a bounded "in" query at a time.
func (s *Store) ByIDs(ctx context.Context, call apix.Call, ids []string) ([]appscatalog.App, error) {
	if err := call.Err(); err != nil {
		return nil, err
	}
	var records []map[string]any
	for start := 0; start < len(ids); start += idsPerQuery {
		chunk := ids[start:min(start+idsPerQuery, len(ids))]
		found, err := s.scan(ctx, []docstore.Filter{{Field: "id", Operator: "in", Value: chunk}})
		if err != nil {
			return nil, err
		}
		records = append(records, found...)
	}
	for i, record := range records {
		records[i] = appscatalog.Redact(record)
	}
	return build(records), nil
}
