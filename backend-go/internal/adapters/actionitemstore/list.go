package actionitemstore

import (
	"context"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Budget is the unit's list read budget.
type Budget = actionitems.Budget

// ListQuery is the unit's list request.
type ListQuery = actionitems.ListQuery

// ListResult is the unit's list outcome.
type ListResult = actionitems.ListResult

// meter spends a Budget. Once spent it stays spent: the read reports truncation.
type meter struct {
	budget    Budget
	now       func() time.Time
	remaining int
	spent     bool
}

func (s *Store) meter(b Budget) *meter {
	return &meter{budget: b, now: s.clock.Now, remaining: b.MaxDocuments}
}

// open reports whether another page may start.
func (m *meter) open() bool {
	if m.spent {
		return false
	}
	if !m.budget.Deadline.IsZero() && !m.now().Before(m.budget.Deadline) {
		m.spent = true
	}
	return !m.spent
}

func (m *meter) charge(documents int) {
	if m.budget.MaxDocuments <= 0 {
		return
	}
	m.remaining -= documents
	if m.remaining < 0 {
		m.spent = true
	}
}

// base returns the filters and orders every bucket of this query shares.
func base(q ListQuery) ([]docstore.Filter, []docstore.ScanOrder) {
	var filters []docstore.Filter
	if q.ConversationID != nil {
		filters = append(filters, docstore.Filter{Field: rules.FieldConversationID, Operator: "==", Value: *q.ConversationID})
	}
	if q.DueStart != nil || q.DueEnd != nil {
		filters = appendRange(filters, rules.FieldDueAt, q.DueStart, q.DueEnd)
		return filters, []docstore.ScanOrder{{Field: rules.FieldDueAt}}
	}
	if q.Start != nil || q.End != nil {
		filters = appendRange(filters, rules.FieldCreatedAt, q.Start, q.End)
		return filters, []docstore.ScanOrder{{Field: rules.FieldCreatedAt, Descending: true}}
	}
	return filters, nil
}

func appendRange(filters []docstore.Filter, field string, from, to *time.Time) []docstore.Filter {
	if from != nil {
		filters = append(filters, docstore.Filter{Field: field, Operator: ">=", Value: *from})
	}
	if to != nil {
		filters = append(filters, docstore.Filter{Field: field, Operator: "<=", Value: *to})
	}
	return filters
}

// List reads one page of the task list. A list never scans a whole collection: the open
// bucket, the compatibility scan for rows with no completed field, and the completed
// bucket are each a bounded prefix, ranked in process.
func (s *Store) List(ctx context.Context, call apix.Call, q ListQuery) (ListResult, error) {
	need, window := rules.Demand(q.Limit, q.Offset)
	m := s.meter(q.Budget)
	var rows []rules.Row
	var documents int
	err := s.read(ctx, call, func(tx *docstore.Tx, owner string) error {
		documents = 0
		reader := bucketReader{tx: tx, owner: owner, query: q, meter: m, documents: &documents}
		var err error
		rows, err = reader.rows(need)
		return err
	})
	if err != nil {
		return ListResult{}, err
	}
	return ListResult{Rows: rules.Window(rows, q.Offset, window), Truncated: m.spent, Documents: documents}, nil
}

// bucketReader reads the buckets of one list query inside one fenced read.
type bucketReader struct {
	tx        *docstore.Tx
	owner     string
	query     ListQuery
	meter     *meter
	documents *int
}

func (r bucketReader) rows(need int) ([]rules.Row, error) {
	if r.query.Completed != nil {
		return r.bucket(r.query.Completed, need)
	}
	open := false
	active, err := r.bucket(&open, need)
	if err != nil {
		return nil, err
	}
	if len(active) < need && r.meter.open() {
		// Old rows with no completed field match no equality filter. With no count
		// aggregation available inside a fenced read (request docstore-tx-count), the
		// bounded compatibility scan runs whenever the open bucket is short.
		scanned, scanErr := r.scan(nil, rules.LegacyScanBudget(need))
		if scanErr != nil {
			return nil, scanErr
		}
		active = rules.MergeLegacy(active, scanned, need)
	}
	if len(active) >= need || !r.meter.open() {
		return active, nil
	}
	done := true
	completed, err := r.bucket(&done, need-len(active))
	if err != nil {
		return nil, err
	}
	return rules.Join(active, completed), nil
}

// bucket reads the rows of one completion bucket, ranked, at most want of them.
func (r bucketReader) bucket(completed *bool, want int) ([]rules.Row, error) {
	scanned, err := r.scan(completed, rules.ScanBudget(want))
	if err != nil {
		return nil, err
	}
	return rules.Rank(rules.Live(scanned), want), nil
}

// scan reads at most maxDocs documents of the query, with an optional completed filter,
// in pages. It returns normalized rows, soft-deleted ones included.
func (r bucketReader) scan(completed *bool, maxDocs int) ([]rules.Row, error) {
	filters, orders := base(r.query)
	if completed != nil {
		filters = append(slices.Clone(filters), docstore.Filter{Field: rules.FieldCompleted, Operator: "==", Value: *completed})
	}
	return scanItems(r.tx, r.owner, itemScan{
		filters: filters, orders: orders, fields: rules.ListProjection(), maxDocs: maxDocs,
		meter: r.meter, documents: r.documents,
	})
}

// itemScan describes one bounded, paged scan of an owner's action items.
type itemScan struct {
	filters   []docstore.Filter
	orders    []docstore.ScanOrder
	fields    []string
	maxDocs   int
	meter     *meter
	documents *int
	// raw leaves rows as stored; otherwise each row is normalized for reading.
	raw bool
}

// scanItems runs the scan page by page until it has maxDocs documents, the collection is
// exhausted or the budget is spent.
func scanItems(tx *docstore.Tx, owner string, scan itemScan) ([]rules.Row, error) {
	parent, err := ownerRef(owner)
	if err != nil {
		return nil, err
	}
	var rows []rules.Row
	page := docstore.GroupScan{Collection: itemsCollection, Filters: scan.filters, Orders: scan.orders, Fields: scan.fields}
	for read := 0; read < scan.maxDocs; {
		if scan.meter != nil && !scan.meter.open() {
			break
		}
		page.Limit = min(rules.ScanPage, scan.maxDocs-read)
		got, scanErr := tx.ScanChildren(parent, page)
		if scanErr != nil {
			return nil, scanErr
		}
		read += len(got)
		if scan.meter != nil {
			scan.meter.charge(len(got))
		}
		if scan.documents != nil {
			*scan.documents += max(1, len(got))
		}
		for _, row := range got {
			fields := rules.Fields(row.Fields)
			if !scan.raw {
				fields = rules.Normalize(fields)
			}
			rows = append(rows, rules.Row{ID: documentID(row.Path), Fields: fields})
		}
		if len(got) < page.Limit {
			break
		}
		last := got[len(got)-1]
		page.AfterPath, page.After = last.Path, cursorValues(scan.orders, last.Fields)
	}
	return rows, nil
}

func cursorValues(orders []docstore.ScanOrder, fields map[string]any) []any {
	values := make([]any, 0, len(orders))
	for _, order := range orders {
		values = append(values, fields[order.Field])
	}
	return values
}

func documentID(path string) string {
	return path[strings.LastIndex(path, "/")+1:]
}

// IDs returns the owner's action-item ids. With completed nil it is every id, soft-deleted
// rows included (the reconciliation census). With completed set it is the non-deleted ids
// of that bucket.
func (s *Store) IDs(ctx context.Context, call apix.Call, completed *bool, budget Budget) (ids []string, truncated bool, err error) {
	m := s.meter(budget)
	err = s.read(ctx, call, func(tx *docstore.Tx, owner string) error {
		scan := itemScan{fields: []string{rules.FieldCompleted, rules.FieldDeleted}, maxDocs: int(^uint(0) >> 1), meter: m}
		if completed != nil {
			scan.filters = []docstore.Filter{{Field: rules.FieldCompleted, Operator: "==", Value: *completed}}
		}
		rows, scanErr := scanItems(tx, owner, scan)
		if scanErr != nil {
			return scanErr
		}
		if completed != nil {
			rows = rules.Live(rows)
		}
		ids = ids[:0]
		for _, row := range rows {
			ids = append(ids, row.ID)
		}
		return nil
	})
	return ids, m.spent, err
}

// fullProjection is every field a single-item response can carry. A scan that must return
// complete items selects it, because a fenced scan requires a projection.
func fullProjection() []string {
	return append(rules.ListProjection(), rules.FieldProvenance, rules.FieldDue, rules.FieldTaskID,
		rules.FieldReminderOrigin, rules.FieldCreationReceipt, rules.FieldSharedFrom)
}

// PendingSync returns the rows the reminders sync needs: up to 50 with a pending sync
// request that are not exported yet, and up to 100 already exported to Apple Reminders,
// newest update first. Soft-deleted rows are left out of both.
func (s *Store) PendingSync(ctx context.Context, call apix.Call) (pending, synced []rules.Row, err error) {
	err = s.read(ctx, call, func(tx *docstore.Tx, owner string) error {
		requested, scanErr := scanItems(tx, owner, itemScan{
			filters: []docstore.Filter{{Field: rules.FieldSyncRequested, Operator: "==", Value: true}},
			fields:  fullProjection(), maxDocs: 50,
		})
		if scanErr != nil {
			return scanErr
		}
		pending = pending[:0]
		for _, row := range rules.Live(requested) {
			if row.Fields[rules.FieldExported] != true {
				pending = append(pending, row)
			}
		}
		exported, scanErr := scanItems(tx, owner, itemScan{
			filters: []docstore.Filter{
				{Field: rules.FieldExportPlatform, Operator: "==", Value: "apple_reminders"},
				{Field: rules.FieldExported, Operator: "==", Value: true},
			},
			fields: fullProjection(), maxDocs: 100,
		})
		synced = rules.SyncedOrder(rules.Live(exported))
		return scanErr
	})
	return pending, synced, err
}

// Count returns the task-progress badge of one conversation: its live items and how many
// of them are completed.
func (s *Store) Count(ctx context.Context, call apix.Call, conversationID string) (rules.Counts, error) {
	var counts rules.Counts
	err := s.read(ctx, call, func(tx *docstore.Tx, owner string) error {
		rows, scanErr := scanItems(tx, owner, itemScan{
			filters: []docstore.Filter{{Field: rules.FieldConversationID, Operator: "==", Value: conversationID}},
			fields:  []string{rules.FieldCompleted, rules.FieldDeleted}, maxDocs: int(^uint(0) >> 1), raw: true,
		})
		if scanErr != nil {
			return scanErr
		}
		var total, completed, deletedTotal, deletedCompleted int64
		for _, row := range rows {
			done := row.Fields[rules.FieldCompleted] == true
			total++
			if done {
				completed++
			}
			if row.Fields.Deleted() {
				deletedTotal++
				if done {
					deletedCompleted++
				}
			}
		}
		counts = rules.CountLive(total, completed, deletedTotal, deletedCompleted)
		return nil
	})
	return counts, err
}
