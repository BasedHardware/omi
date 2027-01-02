package screenframestore

import (
	"context"
	"maps"
	"slices"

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
	// Like Python's get_all, compare the batch before the fenced replacement.
	// The caller still counts every distinct row in its receipt.
	ids := slices.Sorted(maps.Keys(rows))
	var stored []docstore.Snapshot
	if err := s.Docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var err error
		stored, err = tx.GetMany(activityCollection, ids)
		return err
	}); err != nil {
		return err
	}
	return s.write(ctx, call, func(tx *docstore.Tx, owner string) error {
		for i, id := range ids {
			row := rows[id]
			if stored[i].Exists && sameActivity(stored[i].Fields, row) {
				continue
			}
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

// Only scalar values of the same Firestore type can be unchanged.
func sameActivity(stored map[string]any, row screenframes.ActivityRow) bool {
	return maps.EqualFunc(stored, row, func(a, b any) bool {
		switch a.(type) {
		case string, bool, int64, float64:
			return a == b
		}
		return false
	})
}

// ListActivity reads a bounded timestamp-ordered snapshot, with stable document-ID ties.
func (s Store) ListActivity(ctx context.Context, call apix.Call, query screenframes.ActivityQuery) ([]screenframes.ActivityRow, error) {
	var rows []screenframes.ActivityRow
	err := s.Docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var err error
		rows, err = readActivity(tx, query)
		return err
	})
	return rows, err
}

func readActivity(tx docstore.TenantReadTx, query screenframes.ActivityQuery) ([]screenframes.ActivityRow, error) {
	scan := activityScan(query)
	rows := make([]screenframes.ActivityRow, 0, query.Limit)
	for len(rows) < query.Limit {
		scan.Limit = min(500, query.Limit-len(rows))
		page, err := tx.ScanChildren(nil, scan)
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
