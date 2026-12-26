package mcpkeys

import (
	"context"
	"errors"
	"path"
	"slices"
	"time"

	tasks "github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// TenantReads reads MCP goals and action items in fenced snapshots.
type TenantReads struct {
	Docs *docstore.Store
}

// StoredList returns normalized full goal documents in newest-first order.
func (s TenantReads) StoredList(ctx context.Context, call apix.Call, includeInactive bool) ([]mcprest.Document, error) {
	scan := docstore.GroupScan{Collection: "goals", FullDocument: true, Limit: 500}
	if !includeInactive {
		scan.Filters = []docstore.Filter{{Field: "is_active", Operator: "==", Value: true}}
	}
	rows, err := s.scan(ctx, call, scan, 0)
	if err != nil {
		return nil, err
	}
	stored := make([]rules.StoredGoal, 0, len(rows))
	for _, row := range rows {
		stored = append(stored, rules.StoredGoal{ID: path.Base(row.Path), Fields: row.Fields})
	}
	return rules.NormalizeStoredGoals(stored, includeInactive), nil
}

// List ranks live action items before applying the offset and lookahead.
func (s TenantReads) List(ctx context.Context, call apix.Call, q mcprest.ListQuery) ([]mcprest.Document, error) {
	need, window := rules.Demand(q.Limit, q.Offset)
	var rows []mcprest.Document
	err := s.Docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		ranked, listErr := listBuckets(tx, q, need)
		if listErr != nil {
			return listErr
		}
		rows = nil
		for _, row := range rules.Window(ranked, q.Offset, window) {
			row.Fields["id"] = row.ID
			rows = append(rows, row.Fields)
		}
		return nil
	})
	return rows, actionError(err)
}

// Scan the bounded legacy prefix when short, omitting the count optimization.
func listBuckets(tx docstore.TenantReadTx, q mcprest.ListQuery, need int) ([]rules.Row, error) {
	scan := func(completed *bool, bound int) ([]rules.Row, error) {
		query := docstore.GroupScan{Collection: "action_items", Fields: append(tasks.HiddenReadFields(), rules.ListProjection()...), Limit: min(bound, 500)}
		if completed != nil {
			query.Filters = append(query.Filters, docstore.Filter{Field: "completed", Operator: "==", Value: *completed})
		}
		if q.DueStart != nil {
			query.Filters = append(query.Filters, docstore.Filter{Field: "due_at", Operator: ">=", Value: *q.DueStart})
		}
		if q.DueEnd != nil {
			query.Filters = append(query.Filters, docstore.Filter{Field: "due_at", Operator: "<=", Value: *q.DueEnd})
		}
		if q.DueStart != nil || q.DueEnd != nil {
			query.Orders = []docstore.ScanOrder{{Field: "due_at"}}
		}
		fetched, err := scanPages(tx, query, bound)
		if err != nil {
			return nil, err
		}
		rows := make([]rules.Row, 0, len(fetched))
		for _, row := range shownRows(fetched) {
			rows = append(rows, rules.Row{ID: path.Base(row.Path), Fields: row.Fields})
		}
		return rules.Live(rows), nil
	}
	completed := q.Completed != nil && *q.Completed
	rows, err := scan(&completed, rules.ScanBudget(need))
	if err != nil {
		return nil, err
	}
	rows = rules.Rank(rows, need)
	if q.Completed != nil || len(rows) == need {
		return rows, nil
	}
	legacy, err := scan(nil, rules.LegacyScanBudget(need))
	if err != nil {
		return nil, err
	}
	rows = rules.MergeLegacy(rows, legacy, need)
	if len(rows) == need {
		return rows, nil
	}
	completed = true
	done, err := scan(&completed, rules.ScanBudget(need-len(rows)))
	if err != nil {
		return nil, err
	}
	return rules.Join(rows, rules.Rank(done, need-len(rows))), nil
}

// shownRows drops hidden tasks. Removed ones stay: the sync feed reports them as removed.
func shownRows(fetched []docstore.ScanRow) []docstore.ScanRow {
	return slices.DeleteFunc(fetched, func(row docstore.ScanRow) bool { return tasks.Fields(row.Fields).Hidden() })
}

func actionRows(fetched []docstore.ScanRow) []mcprest.Document {
	rows := make([]mcprest.Document, 0, len(fetched))
	for _, row := range fetched {
		fields := row.Fields
		fields["id"] = path.Base(row.Path)
		rows = append(rows, fields)
	}
	return rows
}

// SyncPage returns changed items and a resume position only when another row exists.
func (s TenantReads) SyncPage(ctx context.Context, call apix.Call, since time.Time, after *mcprest.Keyset, limit int) ([]mcprest.Document, *mcprest.Keyset, error) {
	scan := docstore.GroupScan{
		Collection: "action_items", Fields: append(tasks.HiddenReadFields(), rules.ListProjection()...), Limit: min(limit+1, 500),
		Filters: []docstore.Filter{{Field: "updated_at", Operator: ">=", Value: since}},
		Orders:  []docstore.ScanOrder{{Field: "updated_at"}},
	}
	if after != nil {
		scan.After = []any{after.At}
		scan.AfterPath = "users/" + call.Tenant() + "/action_items/" + after.ID
	}
	fetched, err := s.scan(ctx, call, scan, limit+1)
	if err != nil {
		return nil, nil, actionError(err)
	}
	var resume *mcprest.Keyset
	if len(fetched) > limit {
		fetched = fetched[:limit]
		last := fetched[len(fetched)-1]
		at, ok := last.Fields["updated_at"].(time.Time)
		if !ok {
			return nil, nil, errors.New("stored watermark is not a timestamp")
		}
		resume = &mcprest.Keyset{At: at, ID: path.Base(last.Path)}
	}
	return actionRows(shownRows(fetched)), resume, nil
}

func (s TenantReads) scan(ctx context.Context, call apix.Call, scan docstore.GroupScan, bound int) ([]docstore.ScanRow, error) {
	var rows []docstore.ScanRow
	err := s.Docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var readErr error
		rows, readErr = scanPages(tx, scan, bound)
		return readErr
	})
	return rows, err
}

func scanPages(tx docstore.TenantReadTx, query docstore.GroupScan, bound int) ([]docstore.ScanRow, error) {
	var rows []docstore.ScanRow
	for {
		page, err := tx.ScanChildren(nil, query)
		if err != nil {
			return nil, err
		}
		rows = append(rows, page...)
		if len(page) < query.Limit || bound > 0 && len(rows) >= bound {
			return rows, nil
		}
		last := page[len(page)-1]
		query.AfterPath = last.Path
		if len(query.Orders) > 0 {
			query.After = []any{last.Fields[query.Orders[0].Field]}
		}
		if bound > 0 {
			query.Limit = min(500, bound-len(rows))
		}
	}
}

// Python maps a failed action query precondition to its retryable index response.
func actionError(err error) error {
	var call *docstore.CallError
	if errors.As(err, &call) && call.Code == "FailedPrecondition" {
		return mcprest.ErrIndexBuilding
	}
	return err
}
