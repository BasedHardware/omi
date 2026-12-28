package appsstore

import (
	"context"
	"slices"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// taskDates parses date filters. Report any error only after the capability check.
func taskDates(in apix.Input, opts *appscatalog.TaskQuery) error {
	for i, f := range []struct {
		name  string
		field *any
	}{
		{"start_date", &opts.Start}, {"end_date", &opts.End}, {"due_start_date", &opts.DueStart}, {"due_end_date", &opts.DueEnd},
	} {
		values := in.Query(f.name)
		if len(values) == 0 {
			continue
		}
		value := values[len(values)-1]
		if value == "" {
			// FastAPI retains an explicitly empty date as the empty string.
			*f.field = value
			continue
		}
		// The integration route sends exactly ten characters to strptime,
		// and all other nonempty values to datetime.fromisoformat.
		dateOnly := utf8.RuneCountInString(value) == 10
		at, offset, _, valid := pyvalue.ISOFields(value)
		if !valid || (dateOnly && at.Format("2006-01-02") != value) {
			return &apix.Error{Status: 400, Reason: apix.ReasonInvalidRequest, Detail: "Invalid " + f.name + " format. Use ISO format (YYYY-MM-DDTHH:MM:SS.sssZ) or YYYY-MM-DD"}
		}
		if dateOnly && i%2 == 1 {
			at = at.Add(24*time.Hour - time.Microsecond)
		}
		*f.field = at.Add(-offset)
	}
	return nil
}

// Tasks returns only the page authorized for this request by the integration fence.
func (s *Store) Tasks(ctx context.Context, c apix.Call) ([]map[string]any, error) {
	a, ok := ctx.Value(appKey{}).(*appAdmission)
	if !ok || a.uid == "" || a.uid != c.Tenant() || a.app != nil {
		return nil, invalidAppKey()
	}
	return a.rows, c.Err()
}

func readTasks(ctx context.Context, tx *docstore.Tx, uid string, q appscatalog.TaskQuery) ([]map[string]any, error) {
	parent, err := docstore.Doc("users", uid)
	if err != nil {
		return nil, err
	}
	if id := q.ConversationID; id != nil && docstore.StorableID(*id) {
		ref, pathErr := docstore.Doc("users", uid, "conversations", *id)
		if pathErr != nil {
			return nil, pathErr
		}
		var source map[string]any
		if _, readErr := tx.Get(ref, &source); readErr != nil || playback.Quarantined(source) {
			return nil, readErr
		}
	}
	var result []map[string]any
	need, limit := rules.Demand(q.Limit, q.Offset)
	rows, err := taskRows(ctx, tx, parent, q, need)
	if err != nil {
		return nil, err
	}
	page := rules.Window(rows, q.Offset, limit)
	deleted, err := taskSources(tx, parent, uid, page)
	if err != nil {
		return nil, &apix.Error{Status: 503, Reason: apix.ReasonGateUnavailable, Detail: "Action items temporarily unavailable"}
	}
	for _, row := range page {
		id := row.Fields.Text("conversation_id")
		if !deleted[id] {
			row.Fields["id"] = row.ID
			result = append(result, row.Fields)
		}
	}
	return result, nil
}

func taskSources(tx *docstore.Tx, parent docstore.Ref, uid string, page []rules.Row) (docstore.DeletedSet, error) {
	ids, sourceErr := taskSourceIDs(page)
	if sourceErr != nil {
		return nil, sourceErr
	}
	if len(ids) >= 10 {
		markers, err := tx.ScanChildren(parent, docstore.GroupScan{Collection: "deleted_conversations", Fields: []string{"deleted_at"}, Limit: 1})
		if err != nil || len(markers) == 0 {
			return nil, err
		}
	}
	deleted := docstore.DeletedSet{}
	for chunk := range slices.Chunk(ids, 500) {
		refs := make([]docstore.Ref, 0, len(chunk))
		for _, id := range chunk {
			ref, err := docstore.Doc("users", uid, "deleted_conversations", id)
			if err != nil {
				return nil, err
			}
			refs = append(refs, ref)
		}
		markers, err := tx.ExistingChildren(parent, "deleted_conversations", refs)
		if err != nil {
			return nil, err
		}
		for i, ref := range refs {
			_, deleted[chunk[i]] = markers[ref]
		}
	}
	return deleted, nil
}

const taskCollection = "action_items"

// Match database.action_items.get_action_items, including its unfiltered
// count probe before looking for rows with a missing completion flag.
func taskRows(ctx context.Context, tx *docstore.Tx, parent docstore.Ref, q appscatalog.TaskQuery, need int) ([]rules.Row, error) {
	scan := docstore.GroupScan{Collection: taskCollection, Fields: rules.ListProjection()}
	if q.ConversationID != nil {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "conversation_id", Operator: "==", Value: *q.ConversationID})
	}
	due := q.DueStart != nil || q.DueEnd != nil
	if due {
		taskRange(&scan, "due_at", q.DueStart, q.DueEnd, false)
	} else if q.Start != nil || q.End != nil {
		taskRange(&scan, "created_at", q.Start, q.End, true)
	}
	bucket := func(done bool, want int) ([]rules.Row, error) {
		b := scan
		b.Filters = append(b.Filters, docstore.Filter{Field: "completed", Operator: "==", Value: done})
		budget := rules.ScanBudget(want)
		if !done && !due && want > 0 {
			budget = rules.ListHardMax
		}
		rows, err := scanTasks(tx, parent, b, budget)
		return rankTasks(rules.Live(rows), want), err
	}
	if q.Completed != nil {
		return bucket(*q.Completed, need)
	}
	active, bucketErr := bucket(false, need)
	if bucketErr != nil || len(active) >= need {
		return active, bucketErr
	}
	active, legacyErr := includeLegacy(ctx, tx, parent, scan, active, need)
	if legacyErr != nil {
		return nil, legacyErr
	}
	if len(active) >= need {
		return active, nil
	}
	done, err := bucket(true, need-len(active))
	return rules.Join(active, done), err
}

func taskRange(scan *docstore.GroupScan, field string, from, to any, desc bool) {
	if from != nil {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: field, Operator: ">=", Value: from})
	}
	if to != nil {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: field, Operator: "<=", Value: to})
	}
	scan.Orders = []docstore.ScanOrder{{Field: field, Descending: desc}}
	scan.DocumentIDDescending = desc
}

func scanTasks(tx *docstore.Tx, parent docstore.Ref, scan docstore.GroupScan, limit int) ([]rules.Row, error) {
	var rows []rules.Row
	for len(rows) < limit {
		scan.Limit = min(rules.ScanPage, limit-len(rows))
		got, err := tx.ScanChildren(parent, scan)
		if err != nil {
			return nil, err
		}
		for _, row := range got {
			rows = append(rows, rules.Row{ID: row.Path[strings.LastIndex(row.Path, "/")+1:], Fields: rules.Normalize(row.Fields)})
		}
		if len(got) < scan.Limit {
			break
		}
		scan, err = scan.AfterRow(got[len(got)-1])
		if err != nil {
			return nil, err
		}
	}
	return rows, nil
}

// Python sorts stably without an ID tie breaker. For equal dates the explicit
// open bucket precedes the legacy rows, each in Firestore stream order.
func rankTasks(rows []rules.Row, limit int) []rules.Row {
	slices.SortStableFunc(rows, func(a, b rules.Row) int {
		a.ID, b.ID = "", ""
		return rules.Less(a, b)
	})
	return rows[:min(limit, len(rows))]
}

func includeLegacy(ctx context.Context, tx *docstore.Tx, parent docstore.Ref, scan docstore.GroupScan, active []rules.Row, need int) ([]rules.Row, error) {
	legacy := true
	if len(scan.Filters) == 0 {
		canonical, err := tx.CountChildren(ctx, parent, taskCollection, docstore.Filter{Field: "completed", Operator: "in", Value: []any{false, true}})
		if err != nil {
			return nil, err
		}
		total, err := tx.CountChildren(ctx, parent, taskCollection)
		if err != nil {
			return nil, err
		}
		legacy = canonical != total
	}
	if legacy {
		rows, err := scanTasks(tx, parent, scan, rules.LegacyScanBudget(need))
		if err != nil {
			return nil, err
		}
		var open []rules.Row
		for _, row := range rules.Live(rows) {
			if !rules.Truthy(row.Fields[rules.FieldCompleted]) {
				open = append(open, row)
			}
		}
		active = rankTasks(rules.Join(active, open), need)
	}
	return active, nil
}

func taskSourceIDs(page []rules.Row) ([]string, error) {
	var ids []string
	seen := map[string]bool{}
	for _, row := range page {
		if row.Fields["conversation_id"] == nil {
			continue
		}
		id := row.Fields.Text("conversation_id")
		if !docstore.StorableID(id) {
			return nil, docstore.ErrPath
		}
		if !seen[id] {
			ids = append(ids, id)
			seen[id] = true
		}
	}
	return ids, nil
}
