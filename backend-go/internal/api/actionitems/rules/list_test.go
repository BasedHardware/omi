package rules_test

import (
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
)

func ids(rows []rules.Row) []string {
	out := make([]string, 0, len(rows))
	for _, row := range rows {
		out = append(out, row.ID)
	}
	return out
}

func TestDemandAndScanBudgetsBoundEveryListRead(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name          string
		limit, offset int
		need, window  int
	}{
		{name: "the route asks for one row beyond the page to learn whether more exist", limit: 51, offset: 0, need: 51, window: 51},
		{name: "an offset adds to the rows that must be ranked", limit: 51, offset: 100, need: 151, window: 51},
		{name: "no limit means the hard cap", limit: 0, offset: 0, need: 2000, window: 2000},
		{name: "demand never exceeds the hard cap", limit: 501, offset: 5000, need: 2000, window: 501},
		{name: "a negative offset counts as zero", limit: 10, offset: -4, need: 10, window: 10},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			need, window := rules.Demand(tc.limit, tc.offset)
			if need != tc.need || window != tc.window {
				t.Errorf("Demand = (%d, %d), want (%d, %d)", need, window, tc.need, tc.window)
			}
		})
	}
	for rows, want := range map[int]int{0: 0, -1: 0, 51: 83, 1990: 2000, 2000: 2000} {
		if got := rules.ScanBudget(rows); got != want {
			t.Errorf("ScanBudget(%d) = %d, want %d: the page plus 32 documents of deleted slack, capped", rows, got, want)
		}
	}
	for need, want := range map[int]int{1: 128, 16: 128, 51: 408, 2000: 2000} {
		if got := rules.LegacyScanBudget(need); got != want {
			t.Errorf("LegacyScanBudget(%d) = %d, want %d", need, got, want)
		}
	}
}

func TestRankOrdersOpenFirstThenDatedThenSoonestDueThenNewest(t *testing.T) {
	t.Parallel()
	row := func(id string, f rules.Fields) rules.Row { return rules.Row{ID: id, Fields: rules.Normalize(f)} }
	rows := []rules.Row{
		row("done-dated", rules.Fields{"completed": true, "due_at": at("2026-01-01T00:00:00Z")}),
		row("open-undated-old", rules.Fields{"created_at": at("2026-01-01T00:00:00Z")}),
		row("open-undated-new", rules.Fields{"created_at": at("2026-06-01T00:00:00Z")}),
		row("open-due-late", rules.Fields{"due_at": at("2026-09-01T00:00:00Z")}),
		row("open-due-soon", rules.Fields{"due_at": at("2026-08-01T00:00:00Z")}),
		row("open-undated-no-created", rules.Fields{}),
		row("open-due-soon-string", rules.Fields{"due_at": "2026-08-01T00:00:00Z", "created_at": "2026-07-01T00:00:00Z"}),
	}
	got := ids(rules.Rank(rows, 100))
	want := []string{
		"open-due-soon-string", "open-due-soon", "open-due-late", "open-undated-new", "open-undated-old",
		"open-undated-no-created", "done-dated",
	}
	if !slices.Equal(got, want) {
		t.Errorf("order = %v\n   want %v", got, want)
	}
	if rows[0].ID != "done-dated" {
		t.Error("Rank reordered its input")
	}
	if top := ids(rules.Rank(rows, 2)); !slices.Equal(top, want[:2]) {
		t.Errorf("Rank(2) = %v, want %v", top, want[:2])
	}
}

func TestRankKeepsQueryOrderForTies(t *testing.T) {
	t.Parallel()
	same := rules.Fields{"created_at": at("2026-06-01T00:00:00Z"), "completed": false}
	forward := ids(rules.Rank([]rules.Row{{ID: "b", Fields: same}, {ID: "a", Fields: same}, {ID: "c", Fields: same}}, 10))
	backward := ids(rules.Rank([]rules.Row{{ID: "c", Fields: same}, {ID: "a", Fields: same}, {ID: "b", Fields: same}}, 10))
	if !slices.Equal(forward, []string{"b", "a", "c"}) || !slices.Equal(backward, []string{"c", "a", "b"}) {
		t.Errorf("tie order = %v and %v, want original query order", forward, backward)
	}
}

func TestMergeLegacyAddsOpenRowsThatAnEqualityFilterCannotSee(t *testing.T) {
	t.Parallel()
	norm := func(id string, f rules.Fields) rules.Row { return rules.Row{ID: id, Fields: rules.Normalize(f)} }
	open := []rules.Row{norm("open-1", rules.Fields{"completed": false, "created_at": at("2026-06-01T00:00:00Z")})}
	scanned := []rules.Row{
		norm("open-1", rules.Fields{"completed": false}),
		norm("legacy-no-completed", rules.Fields{"created_at": at("2026-07-01T00:00:00Z")}),
		norm("legacy-null-completed", rules.Fields{"completed": nil, "created_at": at("2026-05-01T00:00:00Z")}),
		norm("done", rules.Fields{"completed": true}),
		norm("legacy-deleted", rules.Fields{"deleted": true}),
	}
	got := ids(rules.MergeLegacy(open, scanned, 10))
	want := []string{"legacy-no-completed", "open-1", "legacy-null-completed"}
	if !slices.Equal(got, want) {
		t.Errorf("merged = %v, want %v", got, want)
	}
	if capped := rules.MergeLegacy(open, scanned, 2); len(capped) != 2 {
		t.Errorf("merge kept %d rows, want the 2 that were needed", len(capped))
	}
}

func TestJoinWindowAndPaginateShapeThePage(t *testing.T) {
	t.Parallel()
	rows := func(names ...string) []rules.Row {
		out := make([]rules.Row, 0, len(names))
		for _, name := range names {
			out = append(out, rules.Row{ID: name})
		}
		return out
	}
	joined := rules.Join(rows("a", "b"), rows("b", "c"))
	if !slices.Equal(ids(joined), []string{"a", "b", "c"}) {
		t.Errorf("Join = %v, want the completed bucket after the open one with no repeat", ids(joined))
	}
	if got := ids(rules.Window(rows("a", "b", "c", "d"), 1, 2)); !slices.Equal(got, []string{"b", "c"}) {
		t.Errorf("Window = %v", got)
	}
	if got := rules.Window(rows("a"), 5, 2); len(got) != 0 {
		t.Errorf("an offset past the end must return nothing, got %v", ids(got))
	}
	cases := []struct {
		name      string
		rows      []rules.Row
		truncated bool
		wantIDs   []string
		hasMore   bool
	}{
		{name: "the extra row means more exist and is not returned", rows: rows("a", "b", "c"), wantIDs: []string{"a", "b"}, hasMore: true},
		{name: "a short read is the last page", rows: rows("a"), wantIDs: []string{"a"}},
		{name: "a read the budget cut short always claims more", rows: rows("a"), truncated: true, wantIDs: []string{"a"}, hasMore: true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			page := rules.Paginate(tc.rows, 2, tc.truncated)
			if !slices.Equal(ids(page.Rows), tc.wantIDs) || page.HasMore != tc.hasMore || page.Truncated != tc.truncated {
				t.Errorf("page = %v more=%v truncated=%v", ids(page.Rows), page.HasMore, page.Truncated)
			}
		})
	}
}

func TestLiveDropsSoftDeletedRowsAndSyncedOrderIsNewestUpdateFirst(t *testing.T) {
	t.Parallel()
	rows := []rules.Row{
		{ID: "old", Fields: rules.Fields{"updated_at": at("2026-01-01T00:00:00Z")}},
		{ID: "gone", Fields: rules.Fields{"deleted": true, "updated_at": at("2026-03-01T00:00:00Z")}},
		{ID: "new", Fields: rules.Fields{"updated_at": at("2026-02-01T00:00:00Z")}},
		{ID: "never", Fields: rules.Fields{}},
	}
	if got := ids(rules.SyncedOrder(rules.Live(rows))); !slices.Equal(got, []string{"new", "old", "never"}) {
		t.Errorf("order = %v", got)
	}
}

func TestCountLiveSubtractsSoftDeletedRowsAndStaysConsistent(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name                                             string
		total, completed, deletedTotal, deletedCompleted int64
		want                                             rules.Counts
	}{
		{name: "nothing deleted", total: 3, completed: 2, want: rules.Counts{Total: 3, Completed: 2, Incomplete: 1}},
		{name: "a deleted completed row leaves both counts", total: 3, completed: 2, deletedTotal: 1, deletedCompleted: 1, want: rules.Counts{Total: 2, Completed: 1, Incomplete: 1}},
		{name: "completed is capped at total when a write lands between the two counts", total: 1, completed: 3, want: rules.Counts{Total: 1, Completed: 1}},
		{name: "counts never go below zero", total: 1, completed: 0, deletedTotal: 4, deletedCompleted: 2, want: rules.Counts{}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := rules.CountLive(tc.total, tc.completed, tc.deletedTotal, tc.deletedCompleted); got != tc.want {
				t.Errorf("counts = %+v, want %+v", got, tc.want)
			}
		})
	}
}
