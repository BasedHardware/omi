package screenframestore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const activityCollection = "screen_activity"

// WriteActivity replaces the deduplicated device rows in one deletion-fenced commit.
func (s Store) WriteActivity(ctx context.Context, call apix.Call, rows map[string]screenframes.ActivityRow) error {
	if len(rows) == 0 {
		return nil
	}
	return s.write(ctx, call, func(tx *docstore.Tx, owner string) error {
		for id, row := range rows {
			ref, err := ownerRef(owner, activityCollection, id)
			if err != nil {
				return err
			}
			if err := tx.Set(ref, row); err != nil {
				return err
			}
		}
		return nil
	})
}

// ListActivity reads a bounded timestamp-ordered snapshot, with stable document-ID ties.
func (s Store) ListActivity(ctx context.Context, call apix.Call, query screenframes.ActivityQuery) ([]screenframes.ActivityRow, error) {
	var rows []screenframes.ActivityRow
	err := s.read(ctx, call, func(tx *docstore.Tx, owner string) error {
		ref, err := ownerRef(owner)
		if err != nil {
			return err
		}
		rows, err = readActivity(tx, ref, query)
		return err
	})
	return rows, err
}

func readActivity(tx *docstore.Tx, owner docstore.Ref, query screenframes.ActivityQuery) ([]screenframes.ActivityRow, error) {
	scan := activityScan(query)
	rows := make([]screenframes.ActivityRow, 0, query.Limit)
	for len(rows) < query.Limit {
		scan.Limit = min(500, query.Limit-len(rows))
		page, err := tx.ScanChildren(owner, scan)
		if err != nil {
			return nil, err
		}
		for _, row := range page {
			row.Fields["id"] = documentID(row)
			for _, field := range []string{"timestamp", "appName", "windowTitle"} {
				if _, exists := row.Fields[field]; !exists {
					row.Fields[field] = nil
				}
			}
			rows = append(rows, row.Fields)
		}
		if len(page) < scan.Limit {
			break
		}
		last := page[len(page)-1]
		scan.AfterPath, scan.After = last.Path, []any{last.Fields["timestamp"]}
	}
	return rows, nil
}

func activityScan(query screenframes.ActivityQuery) docstore.GroupScan {
	scan := docstore.GroupScan{
		Collection: activityCollection, Orders: []docstore.ScanOrder{{Field: "timestamp"}},
		FullDocument: !query.Summary,
	}
	// The owner list passes through desktop fields. Summaries never need OCR.
	if query.Summary {
		scan.Fields = []string{"timestamp", "appName", "windowTitle", "deviceName", "clientDeviceId"}
	}
	if query.Start != "" {
		scan.Filters = append(scan.Filters, filter("timestamp", ">=", query.Start), filter("timestamp", "<=", query.End))
	}
	if query.App != "" {
		scan.Filters = append(scan.Filters, filter("appName", "==", query.App))
	}
	return scan
}

func filter(field, op string, v any) docstore.Filter {
	return docstore.Filter{Field: field, Operator: op, Value: v}
}
