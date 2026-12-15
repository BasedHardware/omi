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
)

// ErrUnsupported is a request pagefill does not serve. offset > 0 stays on Python by route rule.
var ErrUnsupported = errors.New("pagefill: offset pages are served by Python")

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

// scoutFields is _Scout.fields for sort_field created_at: sorted({created_at, recording, home_hidden, deleted}).
func scoutFields() []string { return []string{"created_at", "deleted", "home_hidden", "recording"} }

// Plan returns the first window of each branch the page reads, in Python's filter order and in
// the order Fill reads them. A page one or a recent cursor on a v3 Home reads the recent slice,
// then the tail; a tail cursor reads only the tail. An archive page (include_discarded) has no
// limit in Python; its first window here asks for the page size.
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
