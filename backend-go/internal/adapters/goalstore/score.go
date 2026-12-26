package goalstore

import (
	"context"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func localTime[P any](get func(P, any) (bool, error), parent P, now time.Time) (time.Time, error) {
	var user goals.Document
	if _, err := get(parent, &user); err != nil {
		return time.Time{}, err
	}
	name, ok := user["time_zone"].(string)
	if !ok || name == "" || name == "Local" {
		return now, nil
	}
	if zone, err := time.LoadLocation(name); err == nil {
		return now.In(zone), nil
	}
	return now, nil
}

type tally struct{ total, completed int64 }

func (t tally) score(precision float64) float64 {
	if t.total == 0 {
		return 0
	}
	return math.RoundToEven(float64(t.completed)/float64(t.total)*100*precision) / precision
}

func (t tally) tasks() goals.Document {
	return goals.Document{"completed_tasks": t.completed, "total_tasks": t.total}
}

func rangeFilters(field string, start, end time.Time) []docstore.Filter {
	return []docstore.Filter{{Field: field, Operator: ">=", Value: start}, {Field: field, Operator: "<", Value: end}}
}

func scoreDate(req goals.Read, local time.Time) (time.Time, error) {
	date := req.Date
	if date == "" {
		date = local.Format(time.DateOnly)
	}
	return time.ParseInLocation(time.DateOnly, date, local.Location())
}

func dailyScore(tx docstore.TenantReadTx, req goals.Read, now time.Time) (goals.Document, error) {
	local, err := localTime(tx.Get, nil, now)
	if err != nil {
		return nil, err
	}
	start, err := scoreDate(req, local)
	if err != nil {
		return nil, err
	}
	end := start.AddDate(0, 0, 1)
	rows, err := scanAll(tx.ScanChildren, nil, docstore.GroupScan{Collection: "action_items", Fields: append(rules.HiddenReadFields(), "due_at", "deleted", "completed"),
		Filters: rangeFilters("due_at", start, end), Orders: []docstore.ScanOrder{{Field: "due_at"}}})
	if err != nil {
		return nil, err
	}
	var t tally
	for _, row := range rows {
		if hiddenTask(row.Fields) {
			continue
		}
		t.total++
		if truth(row.Fields["completed"]) {
			t.completed++
		}
	}
	daily := t.tasks()
	daily["score"] = int(t.score(1))
	daily["date"] = start.Format(time.DateOnly)
	return daily, nil
}

// TenantReadTx lacks CountChildren. Keep the six indexed counts and
// deletion adjustment in one owner-checked snapshot without scanning all tasks.
func (s *Store) aggregate(ctx context.Context, call apix.Call, req goals.Read, now time.Time) (goals.Document, error) {
	owner := call.Tenant()
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return nil, unavailable(err)
	}
	var result goals.Document
	readErr := s.docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		local, err := localTime(tx.Get, parent, now)
		if err != nil {
			return err
		}
		start, err := scoreDate(req, local)
		if err != nil {
			return err
		}
		result, err = aggregateScores(ctx, tx, parent, start, start.AddDate(0, 0, 1))
		return err
	})
	return result, unavailable(readErr)
}

// uncounted reads the tasks that hiddenTask leaves out, each one once.
func uncounted(tx *docstore.Tx, parent docstore.Ref) ([]docstore.ScanRow, error) {
	var out []docstore.ScanRow
	seen := map[string]bool{}
	for _, mark := range []docstore.Filter{
		equal("deleted", true), equal("pre_pairing_quarantined", true), equal("hidden", true), equal("suppressed", true),
		equal("home_hidden_reason", "pre_account_untrusted_capture"),
	} {
		rows, err := scanAll(tx.ScanChildren, parent, docstore.GroupScan{Collection: "action_items",
			Fields: []string{"due_at", "created_at", "completed"}, Filters: []docstore.Filter{mark}})
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			if !seen[row.Path] {
				seen[row.Path] = true
				out = append(out, row)
			}
		}
	}
	return out, nil
}

func aggregateScores(ctx context.Context, tx *docstore.Tx, parent docstore.Ref, start, end time.Time) (goals.Document, error) {
	deleted, err := uncounted(tx, parent)
	if err != nil {
		return nil, err
	}
	week := start.AddDate(0, 0, -6)
	out := goals.Document{"date": start.Format(time.DateOnly)}
	tallies := make(map[string]tally, 3)
	for _, window := range []scoreWindow{{"daily", "due_at", start}, {"weekly", "created_at", week}, {"overall", "", time.Time{}}} {
		counts, countErr := countWindow(ctx, tx, parent, deleted, window, end)
		if countErr != nil {
			return nil, countErr
		}
		tallies[window.name] = counts
		bucket := counts.tasks()
		bucket["score"] = counts.score(10)
		out[window.name] = bucket
	}
	out["default_tab"] = defaultTab(tallies["daily"], tallies["weekly"], tallies["overall"])
	return out, nil
}

type scoreWindow struct {
	name, field string
	from        time.Time
}

func countWindow(ctx context.Context, tx *docstore.Tx, parent docstore.Ref, deleted []docstore.ScanRow, window scoreWindow, end time.Time) (tally, error) {
	var filters []docstore.Filter
	if window.field != "" {
		filters = rangeFilters(window.field, window.from, end)
	}
	total, err := tx.CountChildren(ctx, parent, "action_items", filters...)
	if err != nil {
		return tally{}, err
	}
	completed, err := tx.CountChildren(ctx, parent, "action_items", append(filters, equal("completed", true))...)
	if err != nil {
		return tally{}, err
	}
	for _, row := range deleted {
		if window.field != "" {
			t, ok := goals.DateTime(row.Fields[window.field])
			if !ok || t.Before(window.from) || !t.Before(end) {
				continue
			}
		}
		total--
		if row.Fields["completed"] == true {
			completed--
		}
	}
	return tally{max(0, total), max(0, completed)}, nil
}

func defaultTab(daily, weekly, overall tally) string {
	d, w, o := daily.score(10), weekly.score(10), overall.score(10)
	if daily.total > 0 && d >= w && d >= o {
		return "daily"
	}
	if w >= o {
		return "weekly"
	}
	return "overall"
}
