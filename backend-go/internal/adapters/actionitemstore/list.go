package actionitemstore

import (
	"context"
	"errors"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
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

// earlyRecording reports whether a list asks for the tasks of a recording that is answered as missing.
func earlyRecording(tx *docstore.Tx, owner string, id *string) (bool, error) {
	if id == nil {
		return false, nil
	}
	var row map[string]any
	_, err := mutationGet(tx, owner)([]string{conversationsCollection, *id}, &row)
	if errors.Is(err, docstore.ErrPath) {
		return false, nil
	}
	return playback.Quarantined(row), err
}

// List reads one page of the task list. A list never scans a whole collection: the open
// bucket, the compatibility scan for rows with no completed field, and the completed
// bucket are each a bounded prefix, ranked in process.
func (s *Store) List(ctx context.Context, call apix.Call, q ListQuery) (ListResult, error) {
	return s.list(ctx, call, q, false)
}

// MCPList applies the hosted privacy filters before ranking and offset slicing.
// The app list keeps its existing projection and ordering.
func (s *Store) MCPList(ctx context.Context, call apix.Call, q ListQuery) (ListResult, error) {
	return s.list(ctx, call, q, true)
}

func (s *Store) list(ctx context.Context, call apix.Call, q ListQuery, hosted bool) (ListResult, error) {
	need, window := rules.Demand(q.Limit, q.Offset)
	m := s.meter(q.Budget)
	var rows []rules.Row
	var documents int
	err := s.readWithCounts(ctx, call, func(tx *docstore.Tx, owner string) error {
		documents, rows = 0, nil
		if hidden, err := earlyRecording(tx, owner, q.ConversationID); err != nil || hidden {
			return err
		}
		reader := bucketReader{hosted: hosted, tx: tx, owner: owner, query: q, meter: m, documents: &documents}
		var err error
		rows, err = reader.rows(ctx, need)
		return err
	})
	if err != nil {
		return ListResult{}, err
	}
	return ListResult{Rows: rules.Window(rows, q.Offset, window), Truncated: m.spent, Documents: documents}, nil
}

// bucketReader reads the buckets of one list query inside one fenced read.
type bucketReader struct {
	search    bool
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
	if len(active) < need && r.meter.open() {
		// Old rows with no completed field match no equality filter, so the open bucket
		// alone would hide them. A bounded compatibility scan finds them; an unfiltered
		// list first asks two counts whether any such row exists and skips the scan when
		// none does. A filtered list always scans, as the Python list does.
		legacy := true
		if filters, _ := base(r.query); len(filters) == 0 || r.search && *r.documents < rules.ScanBudget(need) {
			if legacy, err = r.hasLegacyRows(ctx); err != nil {
				return nil, err
			}
		}
		if legacy && r.meter.open() {
			scanned, scanErr := r.scan(nil, rules.LegacyScanBudget(need))
			if scanErr != nil {
				return nil, scanErr
			}
			active = rules.MergeLegacy(active, scanned, need)
		}
	}
	if r.search || len(active) >= need || !r.meter.open() {
		return active, nil
	}
	done := true
	completed, err := r.bucket(&done, need-len(active))
	if err != nil {
		return nil, err
	}
	return rules.Join(active, completed), nil
}

// hasLegacyRows reports whether the owner has any action item whose completed field is not a
// boolean: the count of rows an equality filter can match differs from the count of all
// rows. Both counts read one snapshot. Each is billed one read per 1,000 counted entries,
// at least one, and that charge is spent from the list budget.
func (r bucketReader) hasLegacyRows(ctx context.Context) (bool, error) {
	parent, err := ownerRef(r.owner)
	if err != nil {
		return false, err
	}
	canonical, err := r.count(ctx, parent, docstore.Filter{Field: rules.FieldCompleted, Operator: "in", Value: []any{false, true}})
	if err != nil {
		return false, err
	}
	total, err := r.count(ctx, parent)
	return canonical != total, err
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
	budget := rules.ScanBudget(want)
	if !r.search && want > 0 && !*completed && r.query.DueStart == nil && r.query.DueEnd == nil {
		// Only a due range streams in list order. Any other prefix is cut by document id or
		// creation date: ranking it hides urgent tasks and makes pages overlap and skip.
		// Rank the whole open set, then cut the page.
		budget = rules.ListHardMax
	}
	scanned, err := r.scan(completed, budget)
	if err != nil {
		return nil, err
	}
	return rules.Rank(rules.Live(scanned), want), nil
}

// scan reads at most maxDocs documents of the query, with an optional completed filter,
// in pages. It returns normalized rows, soft-deleted and hidden ones included: rules.Live drops them.
func (r bucketReader) scan(completed *bool, maxDocs int) ([]rules.Row, error) {
	filters, orders := base(r.query)
	if completed != nil {
		filters = append(slices.Clone(filters), docstore.Filter{Field: rules.FieldCompleted, Operator: "==", Value: *completed})
	}
	parent, err := ownerRef(r.owner)
	if err != nil {
		return nil, err
	}
	fields := rules.ListProjection()
	if !r.hosted && r.query.CheckSources {
		fields = append(fields, "source_conversation_id", "evidence_refs", rules.FieldProvenance)
	}
	rows, err := scanItems(r.tx.ScanChildren, parent, itemScan{
		filters: filters, orders: orders, fields: fields, maxDocs: maxDocs,
		meter: r.meter, documents: r.documents, hosted: r.hosted,
	})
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
	// Follow Python's implicit document ordering.
	// Both created_at DESC indexes end in __name__ DESC.
	desc := len(scan.orders) > 0 && scan.orders[len(scan.orders)-1].Descending
	page := docstore.GroupScan{Collection: itemsCollection, Filters: scan.filters, Orders: scan.orders, Fields: scan.fields, DocumentIDDescending: desc}
	for read := 0; read < scan.maxDocs; {
		if scan.meter != nil && !scan.meter.open() {
			break
		}
		page.Limit = min(rules.ScanPage, scan.maxDocs-read)
		got, scanErr := readPage(parent, page)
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
// rows included (the reconciliation census) and rows with the pre-pairing mark left out. With completed set it is the non-deleted ids
// of that bucket.
func (s *Store) IDs(ctx context.Context, call apix.Call, completed *bool, budget Budget) (ids []string, truncated bool, err error) {
	m := s.meter(budget)
	err = s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		scan := itemScan{fields: append(rules.HiddenReadFields(), rules.FieldCompleted, rules.FieldDeleted), maxDocs: int(^uint(0) >> 1), meter: m}
		if completed != nil {
			scan.fields = append(scan.fields, rules.FieldConversationID, "source_conversation_id", "evidence_refs", rules.FieldProvenance)
			scan.filters = []docstore.Filter{{Field: rules.FieldCompleted, Operator: "==", Value: *completed}}
		}
		rows, scanErr := scanItems(tx.ScanChildren, []string(nil), scan)
		if scanErr != nil {
			return scanErr
		}
		if completed != nil {
			rows, scanErr = visibleRows(tx, rules.Live(rows))
			if scanErr != nil {
				return scanErr
			}
		}
		rows = slices.DeleteFunc(rows, func(row rules.Row) bool { return playback.Quarantined(row.Fields) })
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
	return append(rules.ListProjection(), rules.FieldProvenance, "source_conversation_id", "evidence_refs", rules.FieldDue, rules.FieldTaskID,
		rules.FieldReminderOrigin, rules.FieldCreationReceipt, rules.FieldSharedFrom)
}

// PendingSync returns the rows the reminders sync needs: up to 50 with a pending sync
// request that are not exported yet, and up to 100 already exported to Apple Reminders,
// newest update first. Soft-deleted rows are left out of both.
func (s *Store) PendingSync(ctx context.Context, call apix.Call) (pending, synced []rules.Row, err error) {
	owner := call.Tenant()
	parent, err := ownerRef(owner)
	if err != nil {
		return nil, nil, err
	}
	var held *ticket
	var changed bool
	err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		requested, scanErr := scanItems(tx.ScanChildren, parent, itemScan{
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
		exported, scanErr := scanItems(tx.ScanChildren, parent, itemScan{
			filters: []docstore.Filter{
				{Field: rules.FieldExportPlatform, Operator: "==", Value: "apple_reminders"},
				{Field: rules.FieldExported, Operator: "==", Value: true},
			},
			fields: fullProjection(), maxDocs: 100,
		})
		if scanErr != nil {
			return scanErr
		}
		synced = rules.SyncedOrder(rules.Live(exported))
		shown, err := filterSources(slices.Concat(pending, synced), func(ids []string) ([]docstore.Snapshot, error) {
			markers := make([]docstore.Snapshot, len(ids))
			for i, id := range ids {
				m := &markers[i]
				var err error
				m.Exists, err = mutationGet(tx, owner)([]string{"deleted_conversations", id}, &m.Fields)
				if err != nil {
					return nil, err
				}
			}
			return markers, nil
		})
		if err != nil {
			return err
		}
		visible := map[string]bool{}
		for _, row := range shown {
			visible[row.ID] = true
		}
		hidden := func(row rules.Row) bool { return !visible[row.ID] }
		changed = false
		now := s.clock.Now().UTC().Truncate(time.Microsecond)
		for _, row := range pending {
			if !hidden(row) || row.Fields.Locked() {
				continue
			}
			ref, err := itemRef(owner, row.ID)
			if err != nil {
				return err
			}
			if held == nil {
				t := s.beginTicket(ctx, owner)
				held = &t
			}
			if err := tx.Update(ref, map[string]any{rules.FieldSyncRequested: false, rules.FieldUpdatedAt: now}); err != nil {
				return err
			}
			changed = true
		}
		pending = slices.DeleteFunc(pending, hidden)
		synced = slices.DeleteFunc(synced, hidden)
		return nil
	})
	if held != nil {
		s.finishTicket(ctx, owner, *held)
	}
	if err == nil && changed {
		s.bumpListVersion(ctx, owner)
	}
	return pending, synced, err
}

// Count returns the task-progress badge of one conversation: the items its list can show, and how
// many of them are completed.
func (s *Store) Count(ctx context.Context, call apix.Call, conversationID string) (rules.Counts, error) {
	var counts rules.Counts
	err := s.readWithCounts(ctx, call, func(tx *docstore.Tx, owner string) error {
		parent, err := ownerRef(owner)
		if err != nil {
			return err
		}
		rows, err := scanItems(tx.ScanChildren, parent, itemScan{
			filters: []docstore.Filter{{Field: rules.FieldConversationID, Operator: "==", Value: conversationID}},
			fields:  append(rules.HiddenReadFields(), rules.FieldCompleted, rules.FieldDeleted), maxDocs: int(^uint(0) >> 1), raw: true,
		})
		if err != nil {
			return err
		}
		counts = rules.CountLive(rows)
		return nil
	})
	return counts, err
}

// SearchCandidates mirrors the no-vector path in action_item_lexical_search.py.
// Read finished tasks first against the shared budget, but rank open ones first.
func (s *Store) SearchCandidates(ctx context.Context, call apix.Call) ([]rules.Row, error) {
	now := s.clock.Now()
	since := now.AddDate(0, 0, -365)
	var result []rules.Row
	err := s.readWithCounts(ctx, call, func(tx *docstore.Tx, owner string) error {
		var documents int
		reader := bucketReader{search: true, tx: tx, owner: owner, query: ListQuery{Start: &since}, documents: &documents, meter: s.meter(Budget{Deadline: now.Add(3 * time.Second), MaxDocuments: 2200})}
		done := true
		finished, err := reader.bucket(&done, 50)
		if err != nil {
			return err
		}
		documents = 0
		open, err := reader.rows(ctx, 1000)
		result = rules.Join(open, finished)
		return err
	})
	return result, err
}
