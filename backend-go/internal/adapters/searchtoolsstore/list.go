package searchtoolsstore

import (
	"cmp"
	"context"
	"errors"
	"fmt"
	"path"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/searchtools"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

func instant(v any) time.Time {
	if t, ok := v.(time.Time); ok {
		return t
	}
	return time.Time{}
}

func rank(row docstore.ScanRow) int {
	if row.Fields["completed"] == true {
		return 1
	}
	return 0
}

func compare(a, b docstore.ScanRow) int {
	if d := rank(a) - rank(b); d != 0 {
		return d
	}
	x, y := instant(a.Fields["due_at"]), instant(b.Fields["due_at"])
	if x.IsZero() != y.IsZero() {
		if x.IsZero() {
			return 1
		}
		return -1
	}
	return cmp.Or(x.Compare(y), instant(b.Fields["created_at"]).Compare(instant(a.Fields["created_at"])))
}

// hiddenTask is what no tool lists or changes: a removed task or one with a mark of its own.
func hiddenTask(v map[string]any) bool {
	return v["deleted"] == true || rules.Fields(v).Hidden()
}

func scanTasks(tx *docstore.Tx, parent docstore.Ref, f searchtools.Filters, dates [4]time.Time) ([]docstore.ScanRow, error) {
	scan := docstore.GroupScan{Collection: "action_items", Limit: 500, Fields: append(rules.HiddenReadFields(), "description", "conversation_id", "completed", "is_locked", "deleted", "created_at", "completed_at", "due_at")}
	if f.ConversationID != "" {
		scan.Filters = []docstore.Filter{eq("conversation_id", f.ConversationID)}
	}
	if f.Completed != nil {
		scan.Filters = append(scan.Filters, eq("completed", *f.Completed))
	}
	var rows []docstore.ScanRow
	for range 4 {
		page, err := tx.ScanChildren(parent, scan)
		if err != nil {
			return nil, err
		}
		for _, row := range page {
			v := row.Fields
			if hiddenTask(v) || !within(instant(v["created_at"]), dates[0], dates[1]) || !within(instant(v["due_at"]), dates[2], dates[3]) {
				continue
			}
			rows = append(rows, row)
		}
		if len(page) < scan.Limit {
			break
		}
		scan, err = scan.AfterRow(page[len(page)-1])
		if err != nil {
			return nil, err
		}
	}
	slices.SortStableFunc(rows, compare)
	rows = rows[min(len(rows), f.Offset):]
	return rows[:min(len(rows), f.Limit)], nil
}

// earlyRecording reports whether a list asks for the tasks of a recording that is answered as missing.
func earlyRecording(tx *docstore.Tx, uid, id string) (bool, error) {
	ref, err := docstore.Doc("users", uid, "conversations", id)
	if errors.Is(err, docstore.ErrPath) {
		return false, nil // Not a document id, so no recording: the list is empty by its filter.
	}
	var row fields
	if err == nil {
		_, err = tx.Get(ref, &row)
	}
	return playback.Quarantined(row), err
}

func within(v, lo, hi time.Time) bool {
	if lo.IsZero() && hi.IsZero() {
		return true
	}
	return !v.IsZero() && !v.Before(lo) && (hi.IsZero() || !v.After(hi))
}

// Tasks returns a bounded active-first task page.
func (s Store) Tasks(ctx context.Context, c apix.Call, f searchtools.Filters) (searchtools.Result, error) {
	uid := c.Tenant()
	var dates [4]time.Time
	for i, raw := range []string{f.Start, f.End, f.DueStart, f.DueEnd} {
		if raw == "" {
			continue
		}
		v, e := parse(raw)
		if e != nil {
			text, domainErr := taskError("Invalid date format")
			return searchtools.Result{Text: text}, domainErr
		}
		dates[i] = v
	}
	parent, err := docstore.Doc("users", uid)
	if err != nil {
		return searchtools.Result{}, err
	}
	var result searchtools.Result
	err = s.Docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		zone, e := location(tx, uid)
		if e != nil {
			return e
		}
		var rows []docstore.ScanRow
		hidden, e := earlyRecording(tx, uid, f.ConversationID)
		if e == nil && !hidden {
			rows, e = scanTasks(tx, parent, f, dates)
		}
		if e != nil {
			return e
		}
		result = render(rows, zone, f.Completed)
		return nil
	})
	return result, err
}

func render(rows []docstore.ScanRow, zone *time.Location, completed *bool) searchtools.Result {
	var result searchtools.Result
	var text strings.Builder
	for _, row := range rows {
		v := row.Fields
		if v["is_locked"] == true {
			continue
		}
		desc, id := str(v["description"]), path.Base(row.Path)
		status := "⬜ Pending"
		if rank(row) == 1 {
			status = "✅ Completed"
		}
		source := searchtools.Source{Kind: "task", ID: id, Title: searchtools.Clip(cmp.Or(desc, "Task"), 160), Preview: searchtools.Clip(desc, 600)}
		fmt.Fprintf(&text, "%d. [%s] %s\n   ID: %s\n", len(result.Sources)+1, status, desc, id)
		for i, key := range []string{"created_at", "due_at", "completed_at"} {
			if at := instant(v[key]); !at.IsZero() {
				fmt.Fprintf(&text, "   %s: %s\n", []string{"Created", "Due", "Completed"}[i], display(at, zone))
				if i == 0 {
					stamp := at.UTC().Format(time.RFC3339Nano)
					source.Created = &stamp
				}
			}
		}
		if cid := str(v["conversation_id"]); cid != "" {
			fmt.Fprintf(&text, "   From conversation: %s\n", cid)
		}
		text.WriteString("\n")
		result.Sources = append(result.Sources, source)
	}
	n := len(result.Sources)
	if n == 0 {
		status := ""
		if completed != nil {
			status = map[bool]string{true: " completed", false: " pending"}[*completed]
		}
		result.Text = "No" + status + " action items found."
	} else {
		result.Text = fmt.Sprintf("User Action Items (%d total):\n\n%s", n, strings.TrimSpace(text.String()))
	}
	return result
}
