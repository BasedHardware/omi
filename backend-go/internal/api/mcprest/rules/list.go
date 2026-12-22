package rules

import (
	"cmp"
	"slices"
	"time"
)

// Bounds of a list read. A list never scans a whole collection: every bucket is a bounded
// prefix, and the three numbers below are what bound it.
const (
	// ListHardMax is the most rows one list request can demand or one bucket can scan.
	ListHardMax = 2000
	// DeletedSlack is how many extra documents a bucket scan pulls so that a few
	// soft-deleted rows in the prefix do not leave the page short.
	DeletedSlack = 32
	// ScanPage is the largest page one store scan returns.
	ScanPage = 500
)

// Row is one normalized stored row with its document id.
type Row struct {
	ID     string
	Fields map[string]any
}

// Demand turns a route's limit and offset into the number of rows the read must be able to
// rank (need) and the number it may return after the offset (window). A limit of zero or
// less means "as many as the hard cap allows".
func Demand(limit, offset int) (need, window int) {
	offset = max(0, offset)
	window = ListHardMax
	if limit > 0 {
		window = min(limit, ListHardMax)
	}
	return min(offset+window, ListHardMax), window
}

// ScanBudget is how many documents a bucket scan may read to produce rows live rows: the
// rows themselves plus the deleted slack, never more than the hard cap.
func ScanBudget(rows int) int {
	if rows <= 0 {
		return 0
	}
	return min(ListHardMax, rows+DeletedSlack)
}

// LegacyScanBudget is how many documents the compatibility scan may read when old rows
// with no completed field may exist.
func LegacyScanBudget(need int) int {
	return min(ListHardMax, max(need*8, 128))
}

// Less orders rows for the task list: open before completed, dated before undated, soonest
// due first, then newest created first. Ties preserve Python bucket scan order.
func Less(a, b Row) int {
	return cmp.Or(
		compareBool(Truthy(a.Fields["completed"]), Truthy(b.Fields["completed"])),
		compareBool(a.Fields["due_at"] == nil, b.Fields["due_at"] == nil),
		sortInstant(a.Fields, "due_at", farFuture()).Compare(sortInstant(b.Fields, "due_at", farFuture())),
		sortInstant(b.Fields, "created_at", time.Time{}).Compare(sortInstant(a.Fields, "created_at", time.Time{})),
	)
}

func compareBool(a, b bool) int {
	switch {
	case a == b:
		return 0
	case b:
		return -1
	default:
		return 1
	}
}

func farFuture() time.Time { return time.Date(9999, 12, 31, 23, 59, 59, 999999000, time.UTC) }

func sortInstant(f map[string]any, name string, fallback time.Time) time.Time {
	switch v := f[name].(type) {
	case time.Time:
		return v
	case string:
		if t, ok := ParseISO(v); ok {
			return t.Instant()
		}
	}
	return fallback
}

// Rank sorts rows in list order and keeps the first limit of them. It returns a new slice.
func Rank(rows []Row, limit int) []Row {
	out := slices.Clone(rows)
	slices.SortStableFunc(out, Less)
	if len(out) > limit {
		out = out[:max(0, limit)]
	}
	return out
}

// Live drops soft-deleted rows from a scanned prefix.
func Live(rows []Row) []Row {
	out := make([]Row, 0, len(rows))
	for _, row := range rows {
		if !Truthy(row.Fields["deleted"]) {
			if row.Fields["completed"] == nil {
				row.Fields["completed"] = row.Fields["status"] == "completed"
			}
			out = append(out, row)
		}
	}
	return out
}

// MergeLegacy adds to the open bucket the rows of a compatibility scan that are open and
// not already there, and re-ranks. Rows from before the completed field existed have no
// value an equality filter can match, so the open bucket alone would hide them.
func MergeLegacy(open, scanned []Row, need int) []Row {
	seen := make(map[string]bool, len(open))
	for _, row := range open {
		seen[row.ID] = true
	}
	merged := slices.Clone(open)
	for _, row := range Live(scanned) {
		if seen[row.ID] || Truthy(row.Fields["completed"]) {
			continue
		}
		seen[row.ID] = true
		merged = append(merged, row)
	}
	return Rank(merged, need)
}

// Join puts the completed bucket after the open one, dropping any row already present.
func Join(open, done []Row) []Row {
	seen := make(map[string]bool, len(open))
	for _, row := range open {
		seen[row.ID] = true
	}
	out := slices.Clone(open)
	for _, row := range done {
		if !seen[row.ID] {
			out = append(out, row)
		}
	}
	return out
}

// Window applies the offset and the window to ranked rows. The offset counts live rows,
// which is what a client that adds the number of items it received expects.
func Window(rows []Row, offset, window int) []Row {
	offset = max(0, offset)
	if offset >= len(rows) {
		return nil
	}
	rows = rows[offset:]
	if len(rows) > window {
		rows = rows[:window]
	}
	return rows
}

// ListProjection selects the stored fields used by MCP ranking and projection.
func ListProjection() []string {
	return []string{"owner", "description", "status", "completed", "deleted", "due_at", "source", "created_at", "updated_at", "completed_at", "conversation_id", "is_locked"}
}
