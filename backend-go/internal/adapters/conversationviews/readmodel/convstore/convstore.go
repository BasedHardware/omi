// Package convstore is the read-only Firestore snapshot a conversation read goes through
// (SCA-9191, component C7). It builds the queries of Python's get_conversations_without_photos,
// the document and photo reads of _get_conversation_with_photos, and the subscription read
// of the paid-lock check, all inside one docstore.TenantReadTx.
//
// Every list window is ordered created_at DESC, then document id DESC: the order Python's
// queries get from order_by('created_at', DESCENDING) and Firestore's implicit tie break.
package convstore

import (
	"errors"
	"fmt"
	"math"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	collection = "conversations"
	markers    = "deleted_conversations"
	// page is docstore's largest scan. Python sends one query of up to limit + 512 rows;
	// a longer window is read as consecutive pages in the same snapshot.
	page = 500
)

// ErrSubscription reports a stored subscription Python's strict Subscription parse refuses.
var ErrSubscription = errors.New("convstore: stored subscription does not parse")

type store struct {
	tx     docstore.TenantReadTx
	owner  string
	budget *readmodel.Budget
	marked map[string]bool // the deletion markers Get has read, by conversation id
}

// New returns the Source for owner's reads in tx. Window and Hydrate charge nothing: page
// fill charges their rows one at a time, as Python's budgeted_stream_iter does. Get and
// Photos charge b one document for each document that exists, as budgeted_document_get does.
// Subscription charges nothing: Python reads it through no list budget on either path
// (paid_lock_recovery.eligible from routers/conversations.py:302). The deadline reaches Firestore through the context the caller
// gave ReadTenant.
func New(tx docstore.TenantReadTx, owner string, b *readmodel.Budget) readmodel.Source {
	return store{tx: tx, owner: owner, budget: b, marked: map[string]bool{}}
}

// Window streams one query window. Filters apply in the order given, which is Python's.
func (s store) Window(q readmodel.Query, each func(readmodel.Stored) (bool, error)) error {
	scan := docstore.GroupScan{
		Collection:           collection,
		Orders:               []docstore.ScanOrder{{Field: "created_at", Descending: true}},
		DocumentIDDescending: true,
		Fields:               q.Fields,
		FullDocument:         q.Fields == nil,
		Offset:               q.Offset,
	}
	for _, f := range q.Filters {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: f.Field, Operator: f.Op, Value: f.Value})
	}
	if q.After != nil {
		scan.After = []any{q.After.CreatedAt}
		scan.AfterPath = "users/" + s.owner + "/" + collection + "/" + q.After.ID
	}
	// A Home tail window starts at the cutoff, inclusive; its later pages resume after a row.
	children := func(scan docstore.GroupScan, fn func(docstore.ScanRow) (bool, error)) error {
		return s.tx.ScanChildrenEach(nil, scan, fn)
	}
	first := children
	if q.At != nil {
		at := *q.At
		first = func(scan docstore.GroupScan, fn func(docstore.ScanRow) (bool, error)) error {
			return s.tx.ScanAtEach(nil, scan, fn, at)
		}
	}
	return scanAll(scan, q.Limit, first, children, func(row docstore.ScanRow) (bool, error) { return each(stored(row)) })
}

// scanAll streams up to limit rows to each as pages of at most 500: first, then each later
// page after the last row read, in the same snapshot. A page shorter than asked ends the read,
// and so does the first row each stops at.
func scanAll(scan docstore.GroupScan, limit int, first, next scanPage, each func(docstore.ScanRow) (bool, error)) error {
	total := 0
	for read := first; ; read = next {
		scan.Limit = min(page, limit-total)
		got := 0
		var last docstore.ScanRow
		stopped := false
		err := read(scan, func(row docstore.ScanRow) (bool, error) {
			got++
			last = row
			stop, err := each(row)
			stopped = stop
			return stop, err
		})
		if err != nil || stopped {
			return err
		}
		total += got
		if got < scan.Limit || total == limit {
			return nil
		}
		if scan, err = scan.AfterRow(last); err != nil {
			return err
		}
	}
}

// scanPage streams one page of a window.
type scanPage func(docstore.GroupScan, func(docstore.ScanRow) (bool, error)) error

// Hydrate reads ids in one batch. A missing id is absent from the result. fields, when
// set, is the field mask Python's get_all applies, applied here to the read document.
func (s store) Hydrate(ids []string, fields []string) (map[string]readmodel.Stored, error) {
	snaps, err := s.tx.GetMany(collection, ids)
	if err != nil {
		return nil, err
	}
	out := make(map[string]readmodel.Stored, len(ids))
	for i, snap := range snaps {
		if !snap.Exists {
			continue
		}
		if fields != nil {
			snap.Fields = project(snap.Fields, fields)
		}
		out[ids[i]] = readmodel.Stored{ID: ids[i], Fields: snap.Fields, UpdateTime: snap.UpdateTime}
	}
	return out, nil
}

// project keeps the field paths of a Firestore field mask; a dotted path keeps one nested key.
func project(fields map[string]any, paths []string) map[string]any {
	out := map[string]any{}
	for _, path := range paths {
		src, dst := fields, out
		parts := strings.Split(path, ".")
		for i, part := range parts {
			value, ok := src[part]
			if !ok {
				break
			}
			if i == len(parts)-1 {
				dst[part] = value
				break
			}
			child, ok := value.(map[string]any)
			if !ok {
				break
			}
			sub, ok := dst[part].(map[string]any)
			if !ok {
				sub = map[string]any{}
				dst[part] = sub
			}
			src, dst = child, sub
		}
	}
	return out
}

// charge counts n documents against the shared budget, as Python's ListReadBudget.charge:
// once the allowance is overdrawn the read fails with readmodel.ErrBudgetExhausted.
func (s store) charge(n int) error {
	s.budget.Charged += n
	if s.budget.Charged > s.budget.MaxDocuments {
		return readmodel.ErrBudgetExhausted
	}
	return nil
}

// Get reads one conversation document; false means it does not exist. An existing document
// charges one, as budgeted_document_get. The same batch reads the row's deletion marker, so
// Tombstoned answers for id without a second round trip.
func (s store) Get(id string) (readmodel.Stored, bool, error) {
	snaps, err := s.tx.GetPaths([]string{collection, id}, []string{markers, id})
	if err != nil {
		return readmodel.Stored{}, false, markerUnread(err)
	}
	s.marked[id] = snaps[1].Exists
	if !snaps[0].Exists {
		return readmodel.Stored{}, false, nil
	}
	if err := s.charge(1); err != nil {
		return readmodel.Stored{}, false, err
	}
	return readmodel.Stored{ID: id, Fields: snaps[0].Fields, UpdateTime: snaps[0].UpdateTime}, true, nil
}

// Tombstoned reports whether deleted_conversations/{id} exists: the marker read of
// database/sync_conversation_snapshot.py:resolve_snapshot and media_disclosure.is_visible, one
// document get unless Get read it, unbudgeted there and uncharged here. The caller applies
// resolve_snapshot's id checks (empty, '/', over 256 bytes) first; an id docstore cannot
// address fails with ErrPath.
func (s store) Tombstoned(id string) (bool, error) {
	if gone, read := s.marked[id]; read {
		return gone, nil
	}
	var marker map[string]any
	gone, err := s.tx.Get([]string{markers, id}, &marker)
	if err != nil {
		return false, markerUnread(err)
	}
	return gone, nil
}

func markerUnread(err error) error { return fmt.Errorf("%w: %w", readmodel.ErrMarkerUnread, err) }

// Photos reads every document of the conversation's photos subcollection in document id
// order, as Python's unordered photos_ref.stream() returns them. id is the conversation's
// stored id field, which Python's with_photos uses. Each photo charges one.
func (s store) Photos(id string) ([]any, error) {
	read := func(scan docstore.GroupScan, fn func(docstore.ScanRow) (bool, error)) error {
		return s.tx.ScanChildrenEach([]string{collection, id}, scan, fn)
	}
	var rows []docstore.ScanRow
	err := scanAll(docstore.GroupScan{Collection: "photos", FullDocument: true}, math.MaxInt, read, read, func(row docstore.ScanRow) (bool, error) {
		rows = append(rows, row)
		return false, nil
	})
	if err != nil {
		return nil, err
	}
	if len(rows) > 0 {
		if err := s.charge(len(rows)); err != nil {
			return nil, err
		}
	}
	out := make([]any, len(rows))
	for i, row := range rows {
		out[i] = row.Fields
	}
	return out, nil
}

// Subscription is database/users.py:get_user_valid_subscription(provision=False) as the
// paid-lock check reads it: status and plan from the owner's document as Python's
// Subscription model parses them, then a paid plan whose current_period_end is missing, 0
// or before now reads as the default active basic plan. Without paid access a current
// subscription_promo grant (a prepaid plan) is the plan. An absent document or field is the
// default active basic plan, 'free' is basic, 'pro' is architect
// (LADDER_V1_RETIRE_PRO_ALIAS_ENABLED unset), and any other value fails the parse. It
// charges the page budget nothing: on the list path Python reads it in finish_page's lock heal
// (routers/conversations.py:1651, :302), outside ListReadBudget, and the detail path has no
// list budget.
func (s store) Subscription(now time.Time) (active, isPaid bool, err error) {
	var user map[string]any
	found, err := s.tx.Get(nil, &user)
	if err != nil {
		return false, false, err
	}
	raw, ok := user["subscription"]
	if !found {
		return true, false, nil
	}
	sub, isRow := raw.(map[string]any)
	if ok && !isRow {
		return false, false, ErrSubscription
	}
	plan, status := "basic", "active"
	if value, set := sub["plan"]; set {
		if plan, set = value.(string); !set {
			return false, false, ErrSubscription
		}
	}
	if value, set := sub["status"]; set {
		if status, set = value.(string); !set {
			return false, false, ErrSubscription
		}
	}
	end, ok := periodEnd(sub["current_period_end"])
	if !ok || (status != "active" && status != "inactive") {
		return false, false, ErrSubscription
	}
	known := rules.Subscription{Plan: plan, Active: status == "active"}
	switch plan {
	case "basic", "free":
		known.Plan = rules.Basic
	case "unlimited", "architect", "operator", "plus", "unlimited_v2", "pro": // 'pro' is the architect alias.
	default:
		return false, false, ErrSubscription
	}
	if sub["current_period_end"] != nil {
		known.End = &end
	}
	floor, err := rules.PromoFloor(known, user["subscription_promo"], now)
	switch {
	case err != nil:
		return false, false, ErrSubscription
	case floor != known: // A current grant: active and paid until it ends.
		return true, true, nil
	case known.Plan == rules.Basic:
		return known.Active, false, nil
	default:
		if end == 0 || time.Unix(end, 0).Before(now) {
			return true, false, nil
		}
		return known.Active, true, nil
	}
}

// periodEnd reads current_period_end as Python's Optional[int]: absent or null is 0, and a
// double counts only when it is whole.
func periodEnd(value any) (int64, bool) {
	switch v := value.(type) {
	case nil:
		return 0, true
	case int64:
		return v, true
	case float64:
		return int64(v), v == math.Trunc(v) && !math.IsInf(v, 0)
	default:
		return 0, false
	}
}

func stored(row docstore.ScanRow) readmodel.Stored {
	return readmodel.Stored{ID: row.Path[strings.LastIndex(row.Path, "/")+1:], Fields: row.Fields, UpdateTime: row.UpdateTime}
}
