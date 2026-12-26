package devapistore

import (
	"context"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// ActionItemPage checks sources after ranking and slicing, in the same snapshot.
func (s *Store) ActionItemPage(ctx context.Context, call apix.Call, q developer.PageQuery) (developer.Page, error) {
	var page developer.Page
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		need, window := rules.Demand(q.Limit, q.Offset)
		rows, err := actionWindow(tx, q, need)
		if err != nil {
			return err
		}
		page.Rows, err = visibleActions(tx, rules.Window(rows, q.Offset, window))
		return err
	})
	return page, err
}

func actionWindow(tx docstore.TenantReadTx, q developer.PageQuery, need int) ([]rules.Row, error) {
	if q.Completed != nil {
		return actionBucket(tx, q, q.Completed, need)
	}
	active, err := actionBucket(tx, q, new(false), need)
	if err != nil || len(active) >= need {
		return active, err
	}
	canonical, err := tx.CountChildren("action_items", docstore.Filter{Field: "completed", Operator: "in", Value: []any{false, true}})
	if err != nil {
		return nil, err
	}
	total, err := tx.CountChildren("action_items")
	if err != nil {
		return nil, err
	}
	if canonical != total {
		legacy, e := scanActions(tx, q, nil, rules.LegacyScanBudget(need))
		if e != nil {
			return nil, e
		}
		seen := map[string]bool{}
		for _, r := range active {
			seen[r.ID] = true
		}
		for _, r := range legacy {
			if !seen[r.ID] && !rules.Truthy(r.Fields["completed"]) {
				active = append(active, r)
			}
		}
		active = rankActions(active, need)
	}
	if len(active) >= need {
		return active, nil
	}
	done, err := actionBucket(tx, q, new(true), need-len(active))
	return append(active, done...), err
}

func actionBucket(tx docstore.TenantReadTx, q developer.PageQuery, completed *bool, want int) ([]rules.Row, error) {
	rows, err := scanActions(tx, q, completed, rules.ScanBudget(want))
	return rankActions(rows, want), err
}

// The app uses document ID as its last sort key. The developer endpoint
// preserves query order on ties, including explicit rows before legacy rows.
func rankActions(rows []rules.Row, n int) []rules.Row {
	slices.SortStableFunc(rows, func(a, b rules.Row) int { a.ID, b.ID = "", ""; return rules.Less(a, b) })
	return rows[:min(len(rows), n)]
}

func scanActions(tx docstore.TenantReadTx, q developer.PageQuery, completed *bool, left int) ([]rules.Row, error) {
	scan := docstore.GroupScan{Collection: "action_items", Fields: append(rules.ListProjection(), "pre_pairing_quarantined", "home_hidden_reason", "hidden", "suppressed")}
	if q.Conversation != nil {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "conversation_id", Operator: "==", Value: *q.Conversation})
	}
	if q.Start != nil {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "created_at", Operator: ">=", Value: *q.Start})
	}
	if q.End != nil {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "created_at", Operator: "<=", Value: *q.End})
	}
	if q.Start != nil || q.End != nil {
		scan.Orders = []docstore.ScanOrder{{Field: "created_at", Descending: true}}
		scan.DocumentIDDescending = true
	}
	if completed != nil {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "completed", Operator: "==", Value: *completed})
	}
	var rows []rules.Row
	for left > 0 {
		scan.Limit = min(left, rules.ScanPage)
		raw, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return nil, err
		}
		for _, r := range raw {
			f := rules.Fields(r.Fields)
			if !f.Hidden() && !rules.Truthy(f["deleted"]) {
				rows = append(rows, rules.Row{ID: rowID(r.Path), Fields: rules.Normalize(f)})
			}
		}
		if len(raw) < scan.Limit {
			break
		}
		left -= len(raw)
		scan, err = scan.AfterRow(raw[len(raw)-1])
		if err != nil {
			return nil, err
		}
	}
	return rows, nil
}

func visibleActions(tx docstore.TenantReadTx, rows []rules.Row) ([]developer.Document, error) {
	ids := []string{}
	seen := map[string]bool{}
	for _, r := range rows {
		if id, ok := r.Fields["conversation_id"].(string); ok && !seen[id] {
			ids = append(ids, id)
			seen[id] = true
		}
	}
	markers, err := deletedMarkers(tx, ids)
	if err != nil {
		return nil, &apix.Error{Status: 503, Reason: developer.ReasonUnavailable, Detail: "Action items temporarily unavailable"}
	}
	for i, m := range markers {
		seen[ids[i]] = m.Exists
	}
	var out []developer.Document
	for _, r := range rows {
		if !seen[r.Fields.Text("conversation_id")] && !r.Fields.Locked() {
			r.Fields["id"] = r.ID
			out = append(out, r.Fields)
		}
	}
	return out, nil
}
