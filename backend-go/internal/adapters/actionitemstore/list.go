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

// Python charges before yielding. One extra document proves truncation.
func (m *meter) pageLimit(limit int) int {
	if m != nil && m.budget.MaxDocuments > 0 && m.remaining < limit {
		return m.remaining + 1
	}
	return limit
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
	return s.list(ctx, call, q, false, true)
}

// IntegrationList leaves the marker pass to the integration's grant check.
func (s *Store) IntegrationList(ctx context.Context, call apix.Call, q ListQuery) (ListResult, error) {
	return s.list(ctx, call, q, false, false)
}

// MCPList applies the hosted privacy filters before ranking and offset slicing.
// The app list keeps its existing projection and ordering.
func (s *Store) MCPList(ctx context.Context, call apix.Call, q ListQuery) (ListResult, error) {
	return s.list(ctx, call, q, true, false)
}

func (s *Store) list(ctx context.Context, call apix.Call, q ListQuery, hosted, checkSources bool) (ListResult, error) {
	need, window := rules.Demand(q.Limit, q.Offset)
	m := s.meter(q.Budget)
	var rows []rules.Row
	var documents int
	var more bool
	err := s.readWithCounts(ctx, call, func(tx *docstore.Tx, owner string) error {
		documents = 0
		reader := bucketReader{hosted: hosted, tx: tx, owner: owner, query: q, meter: m, documents: &documents}
		var err error
		rows, err = reader.rows(ctx, need)
		if err != nil {
			return err
		}
		rows = rules.Window(rows, q.Offset, window)
		more = q.Lookahead && q.Limit > 0 && len(rows) == q.Limit
		if more {
			rows = rows[:len(rows)-1]
		}
		// Conversation items are already gated on the single requested source.
		if !checkSources || q.ConversationID != nil && !q.Lookahead {
			return nil
		}
		var ids []string
		for _, row := range rows {
			if id := row.Fields.Text(rules.FieldConversationID); id != "" {
				ids = append(ids, id)
			}
		}
		gone, cost, err := tx.PageDeletions(ids)
		if err != nil {
			return err
		}
		documents += cost
		m.charge(cost)
		rows = slices.DeleteFunc(rows, func(row rules.Row) bool { return gone[row.Fields.Text(rules.FieldConversationID)] })
		return nil
	})
	if err != nil {
		return ListResult{}, err
	}
	return ListResult{Rows: rows, HasMore: more, Truncated: m.spent, Documents: documents}, nil
}

// bucketReader reads the buckets of one list query inside one fenced read.
type bucketReader struct {
	hosted    bool
	tx        *docstore.Tx
	owner     string
	query     ListQuery
	meter     *meter
	documents *int
}

func (r bucketReader) rows(ctx context.Context, need int) ([]rules.Row, error) {
	if r.query.Completed != nil {
		return r.bucket(r.query.Completed, need)
	}
	open := false
	active, err := r.bucket(&open, need)
	if err != nil {
		return nil, err
	}
	if len(active) >= need || !r.meter.open() {
		return active, nil
	}
	// Old rows with no completed field match no equality filter, so the open bucket
	// alone would hide them. A bounded compatibility scan finds them; an unfiltered
	// list first asks two counts whether any such row exists and skips the scan when
	// none does. A filtered list always scans, as the Python list does.
	legacy := true
	if filters, _ := base(r.query); len(filters) == 0 {
		canonical, total, countErr := r.completionCounts(ctx)
		if countErr != nil {
			return nil, countErr
		}
		if total == int64(len(active)) {
			return active, nil
		}
		legacy = canonical != total
	}
	if legacy && r.meter.open() {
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

// Both counts and the open bucket share a snapshot, so the total can prove
// that no completed rows remain without another query.
func (r bucketReader) completionCounts(ctx context.Context) (canonical, total int64, err error) {
	parent, err := ownerRef(r.owner)
	if err != nil {
		return 0, 0, err
	}
	canonical, err = r.count(ctx, parent, docstore.Filter{Field: rules.FieldCompleted, Operator: "in", Value: []any{false, true}})
	if err != nil {
		return 0, 0, err
	}
	total, err = r.count(ctx, parent)
	return canonical, total, err
}

func (r bucketReader) count(ctx context.Context, parent docstore.Ref, filters ...docstore.Filter) (int64, error) {
	n, err := r.tx.CountChildren(ctx, parent, itemsCollection, filters...)
	if err != nil {
		return 0, err
	}
	billed := countReads(n)
	r.meter.charge(billed)
	*r.documents += billed
	return n, nil
}

// countReads is what Firestore bills for an aggregation count of n entries.
func countReads(n int64) int {
	return int(max(1, (n+999)/1000))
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
	parent, err := ownerRef(r.owner)
	if err != nil {
		return nil, err
	}
	fields := append(rules.ListProjection(), "hidden", "suppressed", "pre_pairing_quarantined", "home_hidden_reason")
	rows, err := scanItems(r.tx.ScanChildren, parent, itemScan{
		filters: filters, orders: orders, fields: fields, maxDocs: maxDocs,
		meter: r.meter, documents: r.documents, hosted: r.hosted,
	})
	rows = slices.DeleteFunc(rows, func(row rules.Row) bool { return row.Fields.Hidden() })
	return rows, err
}

// MCPHidden also applies to sync pages, where visible soft tombstones are retained.
func MCPHidden(row map[string]any) bool {
	return rules.Fields(row).Hidden()
}

// itemScan describes one bounded, paged scan of an owner's action items.
type itemScan struct {
	hosted    bool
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
func scanItems[P any](readPage func(P, docstore.GroupScan) ([]docstore.ScanRow, error), parent P, scan itemScan) ([]rules.Row, error) {
	var rows []rules.Row
	// Firestore's implicit document order follows the final explicit order.
	// Both created_at DESC indexes end in __name__ DESC.
	desc := len(scan.orders) > 0 && scan.orders[len(scan.orders)-1].Descending
	page := docstore.GroupScan{Collection: itemsCollection, Filters: scan.filters, Orders: scan.orders, Fields: scan.fields, DocumentIDDescending: desc}
	for read := 0; read < scan.maxDocs; {
		if scan.meter != nil && !scan.meter.open() {
			break
		}
		page.Limit = scan.meter.pageLimit(min(rules.ScanPage, scan.maxDocs-read))
		got, scanErr := readPage(parent, page)
		if scanErr != nil {
			return nil, scanErr
		}
		read += len(got)
		if scan.documents != nil {
			*scan.documents += max(1, len(got))
		}
		if scan.meter != nil {
			scan.meter.charge(len(got))
			if scan.meter.spent {
				got = got[:len(got)-1]
			}
		}
		for _, row := range got {
			fields := scan.itemFields(row)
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

func (scan itemScan) itemFields(row docstore.ScanRow) rules.Fields {
	fields := rules.Fields(row.Fields)
	if !scan.raw {
		fields = rules.Normalize(fields)
		if scan.hosted {
			fields["owner"] = row.Fields["owner"]
		}
	}
	return fields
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
	err = s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		scan := itemScan{fields: []string{rules.FieldCompleted, rules.FieldDeleted}, maxDocs: int(^uint(0) >> 1), meter: m}
		if completed != nil {
			scan.filters = []docstore.Filter{{Field: rules.FieldCompleted, Operator: "==", Value: *completed}}
		}
		rows, scanErr := scanItems(tx.ScanChildren, []string(nil), scan)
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
	err = s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		requested, scanErr := scanItems(tx.ScanChildren, []string(nil), itemScan{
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
		exported, scanErr := scanItems(tx.ScanChildren, []string(nil), itemScan{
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
// of them are completed. It is two count aggregations and a read of the soft-deleted subset,
// all in one snapshot.
func (s *Store) Count(ctx context.Context, call apix.Call, conversationID string) (rules.Counts, error) {
	var counts rules.Counts
	err := s.readWithCounts(ctx, call, func(tx *docstore.Tx, owner string) error {
		parent, err := ownerRef(owner)
		if err != nil {
			return err
		}
		inConversation := docstore.Filter{Field: rules.FieldConversationID, Operator: "==", Value: conversationID}
		total, err := tx.CountChildren(ctx, parent, itemsCollection, inConversation)
		if err != nil {
			return err
		}
		completed, err := tx.CountChildren(ctx, parent, itemsCollection, inConversation,
			docstore.Filter{Field: rules.FieldCompleted, Operator: "==", Value: true})
		if err != nil {
			return err
		}
		// Soft-deleted rows are rare: read that subset and subtract it, which needs no
		// composite index for a filtered aggregation.
		removed, err := scanItems(tx.ScanChildren, parent, itemScan{
			filters: []docstore.Filter{inConversation, {Field: rules.FieldDeleted, Operator: "==", Value: true}},
			fields:  []string{rules.FieldCompleted, rules.FieldDeleted}, maxDocs: int(^uint(0) >> 1), raw: true,
		})
		if err != nil {
			return err
		}
		var removedCompleted int64
		for _, row := range removed {
			if rules.Truthy(row.Fields[rules.FieldCompleted]) {
				removedCompleted++
			}
		}
		counts = rules.CountLive(total, completed, int64(len(removed)), removedCompleted)
		return nil
	})
	return counts, err
}
