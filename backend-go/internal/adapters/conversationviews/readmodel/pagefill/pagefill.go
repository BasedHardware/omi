// Package pagefill fills one page of the conversation list from newest-first Firestore
// windows, as Python's database/conversations.py does (SCA-9191, component C6).
//
// It ports get_conversations_without_photos (the filters and their order), the cursor and
// page-one paths of _collect_visible_conversation_page, _collect_cursor_conversation_page,
// _PageFill (_run, _run_lean, _hydrate), get_home_hybrid_conversations, the list budget's
// charge and check (utils/other/list_budget.py), and the read-deadline prefix of
// routers/conversations.py get_conversations. Offset pages stay on Python.
//
// Budget: pagefill alone charges the rows Window and Hydrate return, one per streamed row and
// all of a hydrate at once, as Python's budgeted_stream_iter and budgeted_get_all do. Each
// window asks for at most one row past what remains, so Go never reads past the row where
// Python's budget stops it.
package pagefill

import (
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// ErrUnsupported is a request pagefill does not serve. offset > 0 stays on Python by route rule.
var ErrUnsupported = errors.New("pagefill: offset pages are served by Python")

// ErrRefillNotTimestamp is a refill after a row whose created_at is not a timestamp: Python
// resumes after any ordering value, Go's Position cannot express it, so Go refuses the page.
var ErrRefillNotTimestamp = errors.New("pagefill: resume after a row whose created_at is not a timestamp")

const (
	// hiddenCap is _HIDDEN_ROW_PAGE_SKIP_CAP: a page under a request budget skips at most this
	// many hidden rows. The list route always has a budget, so the 64-row unbudgeted cap of
	// internal callers never applies here.
	hiddenCap = 512
	// minRPC is LIST_READ_MIN_RPC_SECONDS: no read starts this close to the deadline.
	minRPC = 50 * time.Millisecond

	branchRecent = "recent"
	branchTail   = "tail"
	branchBoth   = "both"
)

// scoutFields matches Python's sorted _Scout.fields for created_at.
func scoutFields() []string {
	return []string{"created_at", "deleted", "home_hidden", "home_hidden_reason", "pre_pairing_quarantined", "recording"}
}

// Scout is _Scout.hidden (database/conversations.py:1475): the stored flags alone hide a raw
// recording (unless the route includes recordings), a home_hidden row (when the route hides
// Home rows) or a tombstone. Python builds it only for a budgeted read that excludes discarded
// rows, while OMI_LIST_LEAN_SKIP_ENABLED is not 0/false/off/no (unset is on, :1483-1485 and
// :1591-1600); the caller passes nil to Fill otherwise.
func Scout(includeRecordings, hideHome bool) func(map[string]any) bool {
	return func(f map[string]any) bool {
		return readmodel.Quarantined(f) || truthy(f["recording"]) && !includeRecordings || hideHome && truthy(f["home_hidden"]) || truthy(f["deleted"])
	}
}

// truthy is Python's bool() on a decoded Firestore value.
func truthy(v any) bool {
	switch x := v.(type) {
	case nil:
		return false
	case bool:
		return x
	case int64:
		return x != 0
	case float64:
		return x != 0
	case string:
		return x != ""
	case []byte:
		return len(x) > 0
	case []any:
		return len(x) > 0
	case map[string]any:
		return len(x) > 0
	}
	return true
}

// Plan returns the first window of each branch the page reads, in Python's filter order and in
// the order Fill reads them. A page one or a recent cursor on a v3 Home reads the recent slice,
// then the tail; a tail cursor reads only the tail. Each Limit is the page size, an upper bound:
// Fill asks the tail only for the rows the recent slice left, and asks the archive scan (which
// Python streams with no limit) only for the rows the page still needs.
func Plan(r readmodel.ListRequest, m readmodel.HomeMode, a *readmodel.Anchor, cur *readmodel.Position) []readmodel.Query {
	_ = a // C8 is cut; the anchor is always nil
	if m.Restart {
		cur = nil
	}
	if m.Cutoff == nil {
		q := base(r, "", nil)
		q.Limit, q.After = r.Limit, cur
		return []readmodel.Query{q}
	}
	recent := base(r, branchRecent, m.Cutoff)
	recent.Limit = r.Limit
	tail := base(r, branchTail, m.Cutoff)
	tail.Limit, tail.At = r.Limit, m.Cutoff
	switch {
	case cur == nil:
	case recentPosition(cur, m.Cutoff):
		recent.After = cur
	default:
		tail.At, tail.After = nil, cur
		return []readmodel.Query{tail}
	}
	return []readmodel.Query{recent, tail}
}

// recentPosition says which Home branch issued a cursor. The integration decodes the token
// against the recent scope, then the tail scope, and sends a token neither issued back to a
// legacy page one (Python's HomeCursorInvalid). Every recent row has created_at > cutoff and
// every tail row created_at <= cutoff, so the decoded position names its branch.
func recentPosition(cur *readmodel.Position, cutoff *time.Time) bool {
	return cur.CreatedAt.After(*cutoff)
}

// base is get_conversations_without_photos' filter chain, in its order, ordered created_at DESC.
func base(r readmodel.ListRequest, branch string, cutoff *time.Time) readmodel.Query {
	var fs []readmodel.Filter
	add := func(field, op string, value any) {
		fs = append(fs, readmodel.Filter{Field: field, Op: op, Value: value})
	}
	if !r.IncludeDiscarded {
		add("discarded", "==", false)
	}
	if branch == branchRecent {
		add("home_list_visible", "==", true)
		add("created_at", ">", *cutoff)
	}
	oneOrIn := func(field string, values []string) {
		switch len(values) {
		case 0:
		case 1:
			add(field, "==", values[0])
		default:
			add(field, "in", append([]string(nil), values...))
		}
	}
	oneOrIn("source", r.Sources)
	oneOrIn("status", r.Statuses)
	// categories: the list route always passes None.
	if r.FolderID != nil && *r.FolderID != "" {
		add("folder_id", "==", *r.FolderID)
	}
	if r.Starred != nil {
		add("starred", "==", *r.Starred)
	}
	if r.Start != nil {
		add("created_at", ">=", *r.Start)
	}
	if r.End != nil {
		add("created_at", "<=", *r.End)
	}
	return readmodel.Query{Filters: fs}
}

// Fill reads one page. visible is is_visible_conversation with the route's options, called on
// the stored fields plus updated_at (an error it returns propagates unless it is
// readmodel.ErrBudgetExhausted, which ends the page truncated as in Python); scout is _Scout.hidden, or nil when OMI_LIST_LEAN_SKIP_ENABLED
// is off; prepare is prepare_conversation_for_read (false = None); mint encodes a cursor for a
// position and branch ("", "recent" or "tail") and returns "" when Python would send none.
//
// Rows holds the prepared rows and Checkpoints one checkpoint per row, so a later finish-phase
// cut keeps a prefix. A read that ends at or past b.ReadDeadline returns Python's route prefix.
func Fill(
	src readmodel.Source,
	r readmodel.ListRequest,
	m readmodel.HomeMode,
	a *readmodel.Anchor,
	cur *readmodel.Position,
	visible func(map[string]any) (bool, error),
	scout func(map[string]any) bool,
	prepare func(readmodel.Stored) (readmodel.Row, bool, error),
	mint func(readmodel.Position, string) string,
	b *readmodel.Budget,
	clk clock.Clock,
) (readmodel.PageResult, error) {
	_ = a // C8 is cut; the anchor is always nil
	if m.Restart {
		// A negotiated Home continuation that cannot be honored restarts at page one.
		r.Offset, cur = 0, nil
	}
	if r.Offset > 0 {
		return readmodel.PageResult{}, ErrUnsupported
	}
	f := &filler{src: src, r: r, visible: visible, prepare: prepare, mint: mint, b: b, clk: clk}
	if !r.IncludeDiscarded {
		f.scout = scout
	}
	// Route: _within_list_page_deadline refuses a read that would start past the deadline.
	if !clk.Now().Before(b.ReadDeadline) {
		return readmodel.PageResult{HasMore: true, Truncated: true}, nil
	}
	var totals readmodel.Checkpoint
	var err error
	if m.Cutoff == nil {
		totals, _, err = f.read("", r.Limit, cur, nil, 0)
	} else {
		totals, err = f.hybrid(r.Limit, cur, m.Cutoff)
	}
	if err != nil {
		return readmodel.PageResult{}, err
	}
	result := readmodel.PageResult{Rows: f.rows, Checkpoints: f.checkpoints, Checkpoint: totals, Truncated: f.reason != ""}
	if !clk.Now().Before(b.ReadDeadline) {
		// Route: a read that ends past the deadline serves the prepared prefix, at the last
		// scanned row's checkpoint (a row prepared as None included), or at the start.
		result.Truncated = true
		result.Checkpoint = readmodel.Checkpoint{HasMore: true}
		if f.scanned != nil {
			result.Checkpoint = *f.scanned
		}
	}
	return result, nil
}

// hybrid is get_home_hybrid_conversations: the indexed slice above the cutoff, then the tail.
func (f *filler) hybrid(limit int, cur *readmodel.Position, cutoff *time.Time) (readmodel.Checkpoint, error) {
	if cur != nil && !recentPosition(cur, cutoff) {
		tail, _, err := f.read(branchTail, limit, cur, cutoff, 0)
		tail.Branch = branchTail
		return tail, err
	}
	recent, recentRows, err := f.read(branchRecent, limit, cur, cutoff, 0)
	if err != nil {
		return readmodel.Checkpoint{}, err
	}
	if recent.HasMore || recentRows >= limit {
		recent.Branch = branchRecent
		return recent, nil
	}
	// The recent slice is exhausted: fill the rest of this page from the top of the tail.
	tail, _, err := f.read(branchTail, limit-recentRows, nil, cutoff, recent.StorageRows)
	if err != nil {
		return readmodel.Checkpoint{}, err
	}
	// If the budget stopped the tail before its first row, resume after the recent slice.
	if recent.StorageRows > 0 && tail.StorageRows == 0 && f.reason != "" {
		tail.HasMore, tail.NextCursor = true, recent.NextCursor
	}
	branch := branchTail
	if recentRows > 0 || cur == nil {
		branch = branchBoth
	}
	return readmodel.Checkpoint{
		StorageRows: recent.StorageRows + tail.StorageRows,
		HasMore:     tail.HasMore,
		HiddenRows:  recent.HiddenRows + tail.HiddenRows,
		NextCursor:  tail.NextCursor,
		Branch:      branch,
	}, nil
}

// filler holds one request's page state across its branch reads.
type filler struct {
	src     readmodel.Source
	r       readmodel.ListRequest
	visible func(map[string]any) (bool, error)
	scout   func(map[string]any) bool
	prepare func(readmodel.Stored) (readmodel.Row, bool, error)
	mint    func(readmodel.Position, string) string
	b       *readmodel.Budget
	clk     clock.Clock

	reason      string // the budget's first exhaustion reason, sticky as in ListReadBudget
	rows        []readmodel.Row
	checkpoints []readmodel.Checkpoint
	scanned     *readmodel.Checkpoint // the last row handed to on_prepared, None included
}
