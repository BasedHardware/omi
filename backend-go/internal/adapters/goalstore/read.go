package goalstore

import (
	"cmp"
	"context"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	pydantic "github.com/BasedHardware/omi/backend-go/internal/api/mcprest/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

func (s *Store) Read(ctx context.Context, call apix.Call, req goals.Read) (any, error) {
	now := s.clock.Now().UTC().Truncate(time.Microsecond)
	var read func(docstore.TenantReadTx) (any, error)
	switch req.Operation {
	case goals.Scores:
		return s.aggregate(ctx, call, req, now)
	case goals.List, goals.Current:
		read = func(tx docstore.TenantReadTx) (any, error) { return list(tx, req, now) }
	case goals.DailyScore:
		read = func(tx docstore.TenantReadTx) (any, error) { return dailyScore(tx, req, now) }
	case goals.Get, goals.Detail, goals.Events, goals.History:
		if _, err := goalRef(call.Tenant(), req.ID); err != nil {
			return nil, missing()
		}
		read = func(tx docstore.TenantReadTx) (any, error) { return readGoal(tx, []string{"goals", req.ID}, req, now) }
	default:
		return nil, missing()
	}
	var result any
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var readErr error
		result, readErr = read(tx)
		return readErr
	})
	return result, unavailable(err)
}

func goalScan(includeEnded bool) docstore.GroupScan {
	q := docstore.GroupScan{Collection: "goals", Fields: []string{
		"title", "desired_outcome", "why_it_matters", "success_criteria", "horizon_at", "status", "focus_rank", "metric", "source",
		"created_at", "updated_at", "ended_at", "latest_progress_sequence", "goal_type", "target_value", "current_value", "min_value",
		"max_value", "unit", "is_active", "advice",
	}}
	if !includeEnded {
		q.Filters = []docstore.Filter{equal("is_active", true)}
	}
	return q
}

func list(tx docstore.TenantReadTx, req goals.Read, now time.Time) (any, error) {
	rows, err := scanAll(tx.ScanChildren, nil, goalScan(req.IncludeEnded))
	if err != nil {
		return nil, err
	}
	list := make([]goals.Document, 0, len(rows))
	for _, row := range rows {
		if v := row.Fields["success_criteria"]; v != nil {
			if _, ok := v.([]any); !ok {
				continue
			}
		}
		g := normalized(rowID(row), row.Fields)
		if req.IncludeEnded || g["is_active"] == true {
			list = append(list, g)
		}
	}
	if req.Operation == goals.Current {
		if len(list) == 0 {
			return (*goals.Document)(nil), nil
		}
		slices.SortStableFunc(list, compareCreated)
		list = list[:min(100, len(list))]
		slices.SortStableFunc(list, func(a, b goals.Document) int {
			if c := cmp.Compare(focusPriority(a), focusPriority(b)); c != 0 {
				return c
			}
			if c := cmp.Compare(number(a["focus_rank"], 5), number(b["focus_rank"], 5)); c != 0 {
				return c
			}
			return compareCreated(a, b)
		})
		return goalResponse(list[0], now), nil
	}
	slices.SortStableFunc(list, func(a, b goals.Document) int { return compareCreated(b, a) })
	for i, g := range list {
		list[i] = goalResponse(g, now)
	}
	return list, nil
}

func compareCreated(a, b goals.Document) int {
	// Python's _coerce_created_at treats even parseable strings as dateless.
	created := func(g goals.Document) time.Time {
		if t, ok := g["created_at"].(time.Time); ok {
			return t
		}
		return time.Time{}
	}
	return created(a).Compare(created(b))
}

func focusPriority(g goals.Document) int {
	if g["status"] == "focused" {
		return 0
	}
	return 1
}

func readGoal(tx docstore.TenantReadTx, ref []string, req goals.Read, now time.Time) (any, error) {
	switch req.Operation {
	case goals.Events:
		return events(tx, ref, req.Limit)
	case goals.History:
		rows, err := tx.ScanChildren(ref, docstore.GroupScan{Collection: "goal_history", Limit: req.Limit,
			Fields: []string{"date", "value", "recorded_at"}, Orders: []docstore.ScanOrder{{Field: "date", Descending: true}}})
		if err != nil {
			return nil, err
		}
		history := make([]goals.Document, 0, len(rows))
		for _, row := range rows {
			f := row.Fields
			value := number(f["value"], 0)
			if _, boolean := f["value"].(bool); boolean {
				value = 0
			}
			history = append(history, goals.Document{"date": text(f["date"]), "value": value, "recorded_at": stamp(f["recorded_at"], now)})
		}
		return history, nil
	case goals.Get, goals.Detail, goals.Current, goals.List, goals.Scores, goals.DailyScore:
	}
	var data goals.Document
	found, err := tx.Get(ref, &data)
	if err != nil {
		return nil, err
	}
	if !found {
		return nil, missing()
	}
	g := normalized(req.ID, data)
	if req.Operation == goals.Detail {
		return detail(tx, ref, req.ID, goalWire(g, now))
	}
	if !validateRead(g) {
		return goals.InvalidStoredGoal{}, nil
	}
	return goalResponse(g, now), nil
}

func events(tx docstore.TenantReadTx, ref []string, limit int) ([]goals.Document, error) {
	stored, err := storedEvents(tx, ref, limit)
	if err != nil {
		return nil, err
	}
	sources, err := sourceStates(tx, nil, stored)
	if err != nil {
		return nil, err
	}
	return visibleEvents(sources, stored), nil
}

// storedEvents includes the events that their conversations hide.
func storedEvents(tx docstore.TenantReadTx, ref []string, limit int) ([]goals.Document, error) {
	rows, err := tx.ScanChildren(ref, docstore.GroupScan{Collection: "events", Limit: limit,
		Fields: []string{"event_id", "goal_id", "sequence", "kind", "summary", "evidence_refs", "metric", "created_at"},
		Orders: []docstore.ScanOrder{{Field: "sequence", Descending: true}}})
	if err != nil {
		return nil, err
	}
	out := make([]goals.Document, 0, len(rows))
	for _, row := range rows {
		f := row.Fields
		if f["event_id"] == nil || f["goal_id"] == nil || integer(f["sequence"]) < 1 || text(f["summary"]) == "" {
			continue
		}
		if _, ok := goals.DateTime(f["created_at"]); !ok {
			continue
		}
		out = append(out, eventWire(f))
	}
	return out, nil
}

func detail(tx docstore.TenantReadTx, ref []string, id string, g goals.Document) (goals.Document, error) {
	threads, err := tx.ScanChildren(nil, docstore.GroupScan{Collection: "workstreams", Limit: 100, Filters: []docstore.Filter{equal("goal_id", id)},
		Fields: []string{"workstream_id", "goal_id", "title", "objective", "status", "current_state_summary",
			"next_review_at", "last_meaningful_progress_at", "latest_event_sequence", "created_at", "updated_at"}})
	if err != nil {
		return nil, err
	}
	threadList := make([]goals.Document, 0, len(threads))
	for _, row := range threads {
		f := fields(row.Fields, "workstream_id", "goal_id", "title", "objective", "status", "current_state_summary", "next_review_at", "last_meaningful_progress_at", "latest_event_sequence", "created_at", "updated_at")
		if f["status"] == "archived" || text(f["title"]) == "" || text(f["objective"]) == "" || f["created_at"] == nil || f["updated_at"] == nil {
			continue
		}
		f["workstream_id"] = rowID(row)
		f["current_state_summary"] = text(f["current_state_summary"])
		f["latest_event_sequence"] = integer(f["latest_event_sequence"])
		threadList = append(threadList, f)
	}
	slices.SortStableFunc(threadList, func(a, b goals.Document) int {
		return stamp(b["updated_at"], time.Time{}).Compare(stamp(a["updated_at"], time.Time{}))
	})
	linked, err := linkedTasks(tx, "goal_id", id)
	if err != nil {
		return nil, err
	}
	progress, err := storedEvents(tx, ref, 100)
	if err != nil {
		return nil, err
	}
	sources, err := sourceStates(tx, linked, progress)
	if err != nil {
		return nil, err
	}
	tasks := make([]goals.Document, 0, len(linked))
	for _, row := range visibleTasks(sources, linked) {
		if task := goalTask(rowID(row), row.Fields, taskKeys()); task != nil {
			tasks = append(tasks, task)
		}
	}
	return goals.Document{"goal": g, "active_threads": threadList, "tasks": tasks,
		"progress_events": visibleEvents(sources, progress)}, nil
}

// hiddenTask is what no route lists or counts: a removed task or one with a mark of its own.
func hiddenTask(f map[string]any) bool { return truth(f["deleted"]) || rules.Fields(f).Hidden() }

// WorkstreamTasks follows the workstream reader's deleted, pre-pairing and source filters.
func WorkstreamTasks(tx docstore.TenantReadTx, id string) ([]goals.Document, error) {
	linked, err := linkedTasks(tx, "workstream_id", id)
	if err != nil {
		return nil, err
	}
	sources, err := sourceStates(tx, linked, nil)
	if err != nil {
		return nil, err
	}
	return workstreamTasks(visibleTasks(sources, linked), taskKeys()), nil
}

// taskKeys names the stored fields that a linked task answers.
func taskKeys() []string {
	return []string{"task_id", "reminder_origin", "creation_receipt", "description", "status", "completed", "goal_id", "workstream_id",
		"owner", "due", "due_at", "due_confidence", "source", "provenance", "priority", "sort_order", "indent_level", "recurrence_rule",
		"recurrence_parent_id", "created_at", "updated_at", "completed_at", "superseded_by", "conversation_id", "is_locked",
		"exported", "export_date", "export_platform", "apple_reminder_id"}
}

// linkedTasks reads the stored tasks of a goal or a workstream, before the check of their sources.
func linkedTasks(tx docstore.TenantReadTx, field, id string) ([]docstore.ScanRow, error) {
	scanned := append(append(rules.HiddenReadFields(), "deleted", "candidate_id", "source_conversation_id", "evidence_refs"), taskKeys()...)
	rows, err := scanAll(tx.ScanChildren, nil, docstore.GroupScan{Collection: "action_items", Filters: []docstore.Filter{equal(field, id)},
		Fields: scanned})
	if err != nil {
		return nil, err
	}
	return slices.DeleteFunc(rows, func(row docstore.ScanRow) bool {
		return truth(row.Fields["deleted"]) || playback.Quarantined(row.Fields)
	}), nil
}

// goalTask returns nil for a task that the goal detail does not show.
func goalTask(id string, f map[string]any, keys []string) goals.Document {
	if _, ok := f["description"].(string); !ok || hiddenTask(f) || f["status"] == nil && f["completed"] == nil {
		return nil
	}
	v := fields(f, keys...)
	v["id"] = id
	if _, exists := f["task_id"]; !exists {
		v["task_id"] = id
	}
	if v["status"] == nil {
		v["status"] = "active"
		if truth(v["completed"]) {
			v["status"] = "completed"
		}
	}
	if v["completed"] == nil {
		v["completed"] = v["status"] == "completed"
	}
	taskDefaults(v)
	return v
}

func taskDefaults(v goals.Document) {
	for key, fallback := range (goals.Document{"owner": "unknown", "source": "legacy", "provenance": []any{}, "sort_order": 0,
		"indent_level": 0, "exported": false, "is_locked": false}) {
		if v[key] == nil {
			v[key] = fallback
		}
	}
}

// MCPGoals reads the whole visible goal set or refuses the page. There is no
// client cursor on this tool. Ordering in memory keeps dateless legacy goals.
func MCPGoals(tx docstore.TenantReadTx, inactive bool) ([]goals.Document, error) {
	scan := goalScan(inactive)
	scan.Limit = 501
	flags := []string{"deleted", "hidden", "suppressed", "pre_pairing_quarantined", "home_hidden_reason", "is_locked"}
	scan.Fields = append(scan.Fields, flags...)
	docs, err := tx.ScanChildren(nil, scan)
	if err != nil {
		return nil, err
	}
	if len(docs) == scan.Limit {
		return nil, goals.Refuse(503, goals.Unavailable, "Goal list exceeds the read budget")
	}
	out := []goals.Document{}
	for _, d := range docs {
		if d.Fields["is_locked"] == true || d.Fields["deleted"] == true || d.Fields["hidden"] == true || d.Fields["suppressed"] == true || d.Fields["pre_pairing_quarantined"] == true || d.Fields["home_hidden_reason"] == "pre_account_untrusted_capture" {
			continue
		}
		g := normalized(rowID(d), d.Fields)
		for _, field := range flags {
			delete(g, field)
		}
		if inactive || g["is_active"] == true {
			out = append(out, g)
		}
	}
	slices.SortStableFunc(out, func(a, b goals.Document) int { return compareCreated(b, a) })
	return out, nil
}

// Python parses linked action items individually and skips invalid rows.
func workstreamTask(id string, f rules.Fields, keys []string) goals.Document {
	if f.Deleted() || f["pre_pairing_quarantined"] == true || f["home_hidden_reason"] == "pre_account_untrusted_capture" {
		return nil
	}
	if _, ok := f["completed"]; !ok && f["status"] == nil {
		return nil
	}
	if completed, ok := f["completed"]; ok && completed == nil {
		return nil
	}
	if locked, ok := f["is_locked"]; ok && locked == nil {
		return nil
	}
	normalized := rules.Normalize(f)
	item, err := rules.Project(id, normalized)
	if err != nil {
		return nil
	}
	v := fields(normalized, keys...)
	v["id"] = id
	if _, set := f["task_id"]; !set {
		v["task_id"] = id
	}
	v["completed"], v["is_locked"], v["exported"] = item.Completed, item.IsLocked, item.Exported
	v["sort_order"], v["indent_level"] = item.SortOrder, item.IndentLevel
	if item.DueConfidence != nil {
		v["due_confidence"] = apix.Float(*item.DueConfidence)
	}
	if item.Due != nil {
		v["due"] = item.Due.Stored()
	}
	refs := make([]goals.Document, 0, len(item.Provenance))
	for _, e := range item.Provenance {
		r := fields(e.Stored(), "kind", "id", "scope", "version", "device_id", "excerpt_hash", "transcript_segment_ids", "start_seconds", "end_seconds")
		if e.StartSeconds != nil {
			r["start_seconds"] = apix.Float(*e.StartSeconds)
		}
		if e.EndSeconds != nil {
			r["end_seconds"] = apix.Float(*e.EndSeconds)
		}
		refs = append(refs, r)
	}
	v["provenance"] = refs
	return v
}

func workstreamTasks(rows []docstore.ScanRow, keys []string) []goals.Document {
	tasks := make([]goals.Document, 0, len(rows))
	for _, row := range rows {
		if task := workstreamTask(rowID(row), row.Fields, keys); task != nil {
			tasks = append(tasks, task)
		}
	}
	return tasks
}

func validateRead(g goals.Document) bool {
	criteria, ok := g["success_criteria"].([]any)
	if !ok {
		return false
	}
	for _, v := range criteria {
		if _, ok := v.(string); !ok {
			return false
		}
	}
	return validFocus(g) && validHorizon(g)
}

func validFocus(g goals.Document) bool {
	if raw := g["focus_rank"]; raw != nil {
		switch v := raw.(type) {
		case int64:
		case string:
			n, err := strconv.ParseInt(strings.TrimSpace(v), 10, 64)
			if err != nil {
				return false
			}
			g["focus_rank"] = n
		case bool:
			g["focus_rank"] = integer(v)
		case float64:
			if float64(int64(v)) != v {
				return false
			}
			g["focus_rank"] = int64(v)
		default:
			return false
		}
	}
	return true
}

func validHorizon(g goals.Document) bool {
	raw := g["horizon_at"]
	if raw == nil {
		return true
	}
	d, ok := horizonTime(raw)
	if !ok || d.Time.Year() < 1 || d.Time.Year() > 9999 {
		return false
	}
	// GoalResponse uses Z for UTC and no suffix for a naive datetime.
	wire := d.ISOFormat()
	if base, utc := strings.CutSuffix(wire, "+00:00"); utc {
		wire = base + "Z"
	}
	g["horizon_at"] = wire
	return true
}

// Only the single-goal response validates stored horizons as Pydantic datetimes.
// Keep the shared goals.DateTime contract for writes, events and score windows.
func horizonTime(raw any) (pydantic.DateTime, bool) {
	switch v := raw.(type) {
	case time.Time:
		return pydantic.DateTime{Time: v, Aware: true}, true
	case int64:
		return horizonEpoch(v, 0), true
	case float64:
		// Pydantic splits a Python float before inferring seconds or milliseconds.
		// Its fractional part is always an absolute fraction of a second.
		if math.IsNaN(v) || math.IsInf(v, 0) {
			return pydantic.DateTime{}, false
		}
		_, fraction := math.Modf(v)
		return horizonEpoch(int64(math.Floor(v)), math.Abs(fraction)), true
	case []byte:
		return horizonText(string(v))
	case string:
		return horizonText(v)
	default:
		return pydantic.DateTime{}, false
	}
}

const epochSecondsLimit = 20_000_000_000

func horizonText(s string) (pydantic.DateTime, bool) {
	if n, err := strconv.ParseInt(s, 10, 64); err == nil {
		return horizonEpoch(n, 0), true
	}
	unsigned := strings.TrimLeft(s, "+-")
	if strings.Trim(unsigned, "0123456789.") != "" {
		return pydantic.ParseDateTime(s)
	}
	// Decimal text is scaled before extracting the fraction, unlike a stored double.
	n, err := strconv.ParseFloat(s, 64)
	if err != nil || strings.HasPrefix(unsigned, ".") {
		return pydantic.DateTime{}, false
	}
	if math.Abs(n) > epochSecondsLimit {
		n /= 1000
	}
	whole := math.Floor(n)
	return horizonEpoch(int64(whole), n-whole), true
}

func horizonEpoch(whole int64, fraction float64) pydantic.DateTime {
	t := time.UnixMilli(whole)
	if whole >= -epochSecondsLimit && whole <= epochSecondsLimit {
		t = time.Unix(whole, 0)
	}
	micros := math.Round(fraction * 1e6)
	return pydantic.DateTime{Time: t.UTC().Add(time.Duration(micros) * time.Microsecond), Aware: true}
}
