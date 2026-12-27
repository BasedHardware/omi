package actionitemstore_test

import (
	"fmt"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
)

func (b bench) seedMany(t *testing.T, count int, fields func(i int) (string, map[string]any)) {
	t.Helper()
	writer := b.docs.Raw.BulkWriter(t.Context())
	for i := range count {
		id, row := fields(i)
		if _, err := writer.Set(b.docs.Raw.Doc(b.path(id)), row); err != nil {
			t.Fatal(err)
		}
	}
	writer.End()
}

func (b bench) list(t *testing.T, q actionitemstore.ListQuery) actionitemstore.ListResult {
	t.Helper()
	result, err := b.store.List(t.Context(), b.call, q)
	if err != nil {
		t.Fatalf("List: %v", err)
	}
	return result
}

func TestListRanksOpenBeforeCompletedAndDatedBeforeUndated(t *testing.T) {
	t.Parallel()
	b := open(t)
	day := func(n int) time.Time { return b.now.AddDate(0, 0, n) }
	b.seed(t, "done-early", map[string]any{"completed": true, "due_at": day(1), "created_at": day(-9)})
	b.seed(t, "open-undated-new", map[string]any{"completed": false, "created_at": day(-1)})
	b.seed(t, "open-undated-old", map[string]any{"completed": false, "created_at": day(-5)})
	b.seed(t, "open-due-late", map[string]any{"completed": false, "due_at": day(7), "created_at": day(-2)})
	b.seed(t, "open-due-soon", map[string]any{"completed": false, "due_at": day(2), "created_at": day(-3)})
	b.seed(t, "legacy-open", map[string]any{"description": "from before the completed field", "created_at": day(-4)})
	b.seed(t, "removed", map[string]any{"completed": false, "deleted": true, "due_at": day(1)})

	want := []string{"open-due-soon", "open-due-late", "open-undated-new", "legacy-open", "open-undated-old", "done-early"}
	if got := rowIDs(b.list(t, actionitemstore.ListQuery{Limit: 50}).Rows); !slices.Equal(got, want) {
		t.Errorf("list order = %v\n want %v", got, want)
	}
	if got := rowIDs(b.list(t, actionitemstore.ListQuery{Limit: 2, Offset: 1}).Rows); !slices.Equal(got, want[1:3]) {
		t.Errorf("offset 1 limit 2 = %v, want %v", got, want[1:3])
	}
	done, notDone := true, false
	if got := rowIDs(b.list(t, actionitemstore.ListQuery{Limit: 50, Completed: &done}).Rows); !slices.Equal(got, []string{"done-early"}) {
		t.Errorf("completed=true = %v", got)
	}
	// A completed=false filter is an equality filter: Python's returns exactly the rows that
	// store false, so the row with no completed field is not in this bucket.
	open := []string{"open-due-soon", "open-due-late", "open-undated-new", "open-undated-old"}
	if got := rowIDs(b.list(t, actionitemstore.ListQuery{Limit: 50, Completed: &notDone}).Rows); !slices.Equal(got, open) {
		t.Errorf("completed=false = %v, want %v", got, open)
	}
}

func TestTheDefaultListScansForOldRowsOnlyWhenTheCountsSayOneExists(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.seed(t, "open-a", map[string]any{"completed": false})
	b.seed(t, "open-b", map[string]any{"completed": false})
	b.seed(t, "done", map[string]any{"completed": true})
	canonical := b.list(t, actionitemstore.ListQuery{Limit: 50})
	// Two open rows, two count reads, one completed row: no compatibility scan.
	if len(canonical.Rows) != 3 || canonical.Documents != 5 {
		t.Errorf("every row stores completed: %d rows for %d billed documents, want 3 for 5", len(canonical.Rows), canonical.Documents)
	}
	b.seed(t, "legacy", map[string]any{"description": "from before the completed field"})
	mixed := b.list(t, actionitemstore.ListQuery{Limit: 50})
	// The counts now differ, so the scan of all four rows runs as well.
	if !slices.Contains(rowIDs(mixed.Rows), "legacy") || len(mixed.Rows) != 4 || mixed.Documents != 9 {
		t.Errorf("one old row: rows %v for %d billed documents, want 4 rows for 9", rowIDs(mixed.Rows), mixed.Documents)
	}
	spent := b.list(t, actionitemstore.ListQuery{Limit: 50, Budget: actionitemstore.Budget{MaxDocuments: 3}})
	if !spent.Truncated || slices.Contains(rowIDs(spent.Rows), "legacy") {
		t.Errorf("a budget the counts spend must stop before the scan: rows %v truncated %v", rowIDs(spent.Rows), spent.Truncated)
	}
}

func TestListReturnsNormalizedRows(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.seed(t, "a", map[string]any{"description": "legacy", "created_at": "2026-01-02T03:04:05"})
	rows := b.list(t, actionitemstore.ListQuery{Limit: 10}).Rows
	if len(rows) != 1 {
		t.Fatalf("rows = %v", rows)
	}
	got := rows[0].Fields
	created, isInstant := got["created_at"].(time.Time)
	if got["status"] != "active" || got["completed"] != false || got["owner"] != rules.DefaultOwner || !isInstant ||
		!created.Equal(time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)) {
		t.Errorf("row not normalized: %#v", got)
	}
}

func TestListFiltersByConversationAndByDateRange(t *testing.T) {
	t.Parallel()
	b := open(t)
	day := func(n int) time.Time { return b.now.AddDate(0, 0, n) }
	b.seed(t, "c1-a", map[string]any{"completed": false, "conversation_id": "c1", "created_at": day(-1), "due_at": day(3)})
	b.seed(t, "c1-b", map[string]any{"completed": true, "conversation_id": "c1", "created_at": day(-8), "due_at": day(9)})
	b.seed(t, "c2-a", map[string]any{"completed": false, "conversation_id": "c2", "created_at": day(-2), "due_at": day(4)})
	conversation := "c1"
	if got := rowIDs(b.list(t, actionitemstore.ListQuery{Limit: 10, ConversationID: &conversation}).Rows); !slices.Equal(got, []string{"c1-a", "c1-b"}) {
		t.Errorf("conversation c1 = %v", got)
	}
	from, to := day(-3), day(0)
	if got := rowIDs(b.list(t, actionitemstore.ListQuery{Limit: 10, Start: &from, End: &to}).Rows); !slices.Equal(got, []string{"c1-a", "c2-a"}) {
		t.Errorf("created in the last three days = %v", got)
	}
	dueFrom, dueTo := day(4), day(10)
	if got := rowIDs(b.list(t, actionitemstore.ListQuery{Limit: 10, DueStart: &dueFrom, DueEnd: &dueTo}).Rows); !slices.Equal(got, []string{"c2-a", "c1-b"}) {
		t.Errorf("due between day 4 and day 10 = %v", got)
	}
}

func TestListReadsABucketLargerThanOneScanPage(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.seedMany(t, 620, func(i int) (string, map[string]any) {
		return fmt.Sprintf("row%04d", i), map[string]any{"completed": false, "created_at": b.now.Add(-time.Duration(i) * time.Minute)}
	})
	result := b.list(t, actionitemstore.ListQuery{Limit: 601})
	if len(result.Rows) != 601 || result.Truncated {
		t.Fatalf("rows = %d truncated = %v, want 601 complete", len(result.Rows), result.Truncated)
	}
	if result.Rows[0].ID != "row0000" || result.Rows[600].ID != "row0600" {
		t.Errorf("first %s last %s: newest created must come first across scan pages", result.Rows[0].ID, result.Rows[600].ID)
	}
	if result.Documents < 620 || result.Documents > 2*(601+rules.DeletedSlack) {
		t.Errorf("billed documents = %d for a 601-row page of 620", result.Documents)
	}
}

func TestOpenPagesAreCutFromTheWholeOpenSet(t *testing.T) {
	t.Parallel()
	b := open(t)
	const count = 150
	// The document ids run against the due dates, so an id-ordered prefix holds the least urgent.
	b.seedMany(t, count, func(i int) (string, map[string]any) {
		return fmt.Sprintf("task-%03d", i), map[string]any{
			"completed": false, "due_at": b.now.AddDate(0, 0, count-i), "created_at": b.now.AddDate(0, 0, -i),
		}
	})
	want := make([]string, count)
	for i := range count {
		want[i] = fmt.Sprintf("task-%03d", count-1-i)
	}
	notDone, from := false, b.now.AddDate(-1, 0, 0)
	for name, query := range map[string]actionitemstore.ListQuery{
		"default": {}, "open only": {Completed: &notDone}, "created range": {Start: &from},
	} {
		var got []string
		for query.Limit = 50; query.Offset < count; query.Offset += query.Limit {
			got = append(got, rowIDs(b.list(t, query).Rows)...)
		}
		if !slices.Equal(got, want) {
			t.Errorf("%s: pages = %v\n want %v", name, got, want)
		}
	}
}

func TestListStopsAtItsDocumentBudgetAndSaysSo(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.seedMany(t, 620, func(i int) (string, map[string]any) {
		return fmt.Sprintf("row%04d", i), map[string]any{"completed": false}
	})
	result := b.list(t, actionitemstore.ListQuery{Limit: 601, Budget: actionitemstore.Budget{MaxDocuments: 400}})
	if !result.Truncated || len(result.Rows) != 500 {
		t.Errorf("rows = %d truncated = %v: a spent budget stops after the page that spent it and is reported", len(result.Rows), result.Truncated)
	}
	spent := b.list(t, actionitemstore.ListQuery{Limit: 601, Budget: actionitemstore.Budget{Deadline: b.now}})
	if !spent.Truncated || len(spent.Rows) != 0 {
		t.Errorf("rows = %d truncated = %v: a passed deadline starts no page", len(spent.Rows), spent.Truncated)
	}
	whole := b.list(t, actionitemstore.ListQuery{Limit: 10})
	if whole.Truncated || len(whole.Rows) != 10 {
		t.Errorf("an unbudgeted read was truncated: %d rows, truncated %v", len(whole.Rows), whole.Truncated)
	}
}

func TestIDsReturnsTheCensusOrOneLiveBucket(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.seed(t, "open", map[string]any{"completed": false})
	b.seed(t, "done", map[string]any{"completed": true})
	b.seed(t, "done-removed", map[string]any{"completed": true, "deleted": true})
	b.seed(t, "legacy", map[string]any{"description": "x"})
	all, truncated, err := b.store.IDs(t.Context(), b.call, nil, actionitemstore.Budget{})
	if err != nil || truncated || !slices.Equal(all, []string{"done", "done-removed", "legacy", "open"}) {
		t.Errorf("census = %v truncated %v err %v", all, truncated, err)
	}
	done := true
	completed, _, err := b.store.IDs(t.Context(), b.call, &done, actionitemstore.Budget{})
	if err != nil || !slices.Equal(completed, []string{"done"}) {
		t.Errorf("completed ids = %v err %v", completed, err)
	}
}

func TestPendingSyncSplitsRequestedFromExported(t *testing.T) {
	t.Parallel()
	b := open(t)
	at := func(minutes int) time.Time { return b.now.Add(time.Duration(minutes) * time.Minute) }
	b.seed(t, "wants-sync", map[string]any{"sync_requested": true, "description": "A"})
	b.seed(t, "wants-sync-removed", map[string]any{"sync_requested": true, "deleted": true})
	b.seed(t, "already-out", map[string]any{"sync_requested": true, "exported": true, "export_platform": "apple_reminders", "updated_at": at(1)})
	b.seed(t, "out-newer", map[string]any{"exported": true, "export_platform": "apple_reminders", "updated_at": at(5), "apple_reminder_id": "r-1"})
	b.seed(t, "other-platform", map[string]any{"exported": true, "export_platform": "todoist"})
	pending, synced, err := b.store.PendingSync(t.Context(), b.call)
	if err != nil {
		t.Fatal(err)
	}
	if got := rowIDs(pending); !slices.Equal(got, []string{"wants-sync"}) {
		t.Errorf("pending = %v", got)
	}
	if got := rowIDs(synced); !slices.Equal(got, []string{"out-newer", "already-out"}) {
		t.Errorf("synced = %v, want newest update first", got)
	}
	if synced[0].Fields["apple_reminder_id"] != "r-1" || pending[0].Fields["description"] != "A" {
		t.Error("sync rows must be complete items, not the list projection")
	}
}

func TestCountLeavesSoftDeletedRowsOutOfBothNumbers(t *testing.T) {
	t.Parallel()
	b := open(t)
	rows := map[string]map[string]any{
		"open": {"completed": false}, "done": {"completed": true}, "legacy": {"description": "x"},
		"done-removed": {"completed": true, "deleted": true}, "open-removed": {"completed": false, "deleted": true},
	}
	for id, fields := range rows {
		fields["conversation_id"] = "c1"
		b.seed(t, id, fields)
	}
	b.seed(t, "elsewhere", map[string]any{"completed": true, "conversation_id": "c2"})
	counts, err := b.store.Count(t.Context(), b.call, "c1")
	if err != nil || counts != (rules.Counts{Total: 3, Completed: 1, Incomplete: 2}) {
		t.Errorf("counts = %+v err %v, want 3 live of which 1 completed", counts, err)
	}
	empty, err := b.store.Count(t.Context(), b.call, "no-such-conversation")
	if err != nil || empty != (rules.Counts{}) {
		t.Errorf("counts of an unknown conversation = %+v err %v", empty, err)
	}
}

func TestConversationReportsVisibilityAndLock(t *testing.T) {
	t.Parallel()
	b := open(t)
	set := func(id string, fields map[string]any) {
		if _, err := b.docs.Raw.Doc("users/"+b.uid+"/conversations/"+id).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	set("plain", map[string]any{"title": "x"})
	set("locked", map[string]any{"is_locked": true})
	set("gone", map[string]any{"deleted": true})
	set("early", map[string]any{"pre_pairing_quarantined": true})
	set("early-reason", map[string]any{"home_hidden_reason": "pre_account_untrusted_capture"})
	want := map[string]actionitemstore.ConversationState{
		"early": {}, "early-reason": {}, "plain": {Visible: true}, "locked": {Visible: true, Locked: true}, "gone": {}, "never": {},
	}
	for id, state := range want {
		got, err := b.store.Conversation(t.Context(), b.call, id)
		if err != nil || got != state {
			t.Errorf("conversation %s = %+v err %v, want %+v", id, got, err, state)
		}
	}
}
