package goalstore

import (
	"errors"
	"fmt"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func fixture(t *testing.T) (docstoretest.Bench, *Store, apix.Call) {
	t.Helper()
	b := docstoretest.Open(t)
	now := time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)
	return b, New(b.Store, clock.Fixed{T: now}, func() string { return "00112233-4455-6677-8899-aabbccddeeff" }, nil), apitest.CallForTest(t, "owner")
}

func seed(t *testing.T, b docstoretest.Bench, path string, data goals.Document) {
	t.Helper()
	if _, err := b.Raw.Doc("users/owner"+path).Set(t.Context(), data); err != nil {
		t.Fatal(err)
	}
}

func requireConflict(t *testing.T, err error) {
	t.Helper()
	var response *apix.Error
	if !errors.As(err, &response) || response.Status != 409 {
		t.Fatalf("error = %v, want HTTP 409", err)
	}
}

func write(t *testing.T, s *Store, call apix.Call, w goals.Write) goals.Document {
	t.Helper()
	result, err := s.Write(t.Context(), call, w)
	if err != nil {
		t.Fatal(err)
	}
	return result
}

func read(t *testing.T, s *Store, call apix.Call, r goals.Read) any {
	t.Helper()
	value, err := s.Read(t.Context(), call, r)
	if err != nil {
		t.Fatal(err)
	}
	return value
}

func TestCanonicalCreateReplayAndGeneration(t *testing.T) {
	t.Parallel()
	b, s, call := fixture(t)
	seed(t, b, "/task_intelligence_control/state", goals.Document{"account_generation": 3})
	f := goals.Document{"title": "Walk", "desired_outcome": "Walk", "status": "background", "source": "user", "success_criteria": []any{}}
	command := goals.Write{Operation: goals.Create, Key: "new", Generation: 3, Fields: f}
	first := write(t, s, call, command)
	if second := write(t, s, call, command); second["id"] != first["id"] {
		t.Fatal("changed identity on replay")
	}
	f["title"] = "Run"
	_, err := s.Write(t.Context(), call, command)
	requireConflict(t, err)
	f["title"] = "Walk"
	command.Generation = 2
	_, err = s.Write(t.Context(), call, command)
	requireConflict(t, err)
}

func TestProgressJournalConcurrentReplayAndLocalHistory(t *testing.T) {
	t.Parallel()
	b, s, call := fixture(t)
	seed(t, b, "", goals.Document{"time_zone": "America/Los_Angeles"})
	seed(t, b, "/goals/g1", goals.Document{"is_active": true})
	const writers = 3
	var workers sync.WaitGroup
	failures := make(chan error, writers)
	for i := range writers {
		workers.Go(func() {
			w := goals.Write{Operation: goals.Append, ID: "g1", Key: fmt.Sprint(i), Fields: goals.Document{"kind": "metric_update",
				"summary": "Read a chapter", "evidence_refs": []any{}, "metric": goals.Document{"type": "numeric", "current": float64(i), "target": 5.0}}}
			first, err := s.Write(t.Context(), call, w)
			if err != nil {
				failures <- err
				return
			}
			replay, err := s.Write(t.Context(), call, w)
			if err != nil {
				failures <- err
				return
			}
			if replay["sequence"] != first["sequence"] {
				failures <- errors.New("replay changed sequence")
			}
		})
	}
	workers.Wait()
	close(failures)
	for err := range failures {
		t.Fatal(err)
	}
	value := read(t, s, call, goals.Read{Operation: goals.Events, ID: "g1", Limit: 100})
	events, ok := value.([]goals.Document)
	if !ok || len(events) != writers || events[0]["sequence"] != int64(writers) || events[2]["sequence"] != int64(1) {
		t.Fatalf("events = %v", value)
	}
	value = read(t, s, call, goals.Read{Operation: goals.History, ID: "g1", Limit: 30})
	history, ok := value.([]goals.Document)
	if !ok || len(history) != 1 || history[0]["date"] != "2026-01-01" {
		t.Fatalf("history = %v", value)
	}
}

func TestFocusReplacementAndLifecycleDetach(t *testing.T) {
	t.Parallel()
	b, s, call := fixture(t)
	for rank := range 5 {
		seed(t, b, fmt.Sprintf("/goals/g%d", rank), goals.Document{"status": "focused", "focus_rank": rank, "is_active": true})
	}
	seed(t, b, "/goals/next", goals.Document{"is_active": true})
	seed(t, b, "/action_items/task", goals.Document{"goal_id": "next", "description": "test", "completed": false})
	seed(t, b, "/workstreams/thread", goals.Document{"goal_id": "next"})
	w := goals.Write{Operation: goals.Focus, ID: "next", Key: "focus", Fields: goals.Document{"replacement_goal_id": nil, "focus_rank": nil}}
	_, err := s.Write(t.Context(), call, w)
	requireConflict(t, err)
	w.Fields["replacement_goal_id"] = "g2"
	if g := write(t, s, call, w); g["focus_rank"] != int64(2) {
		t.Fatalf("focus = %v", g)
	}
	w = goals.Write{Operation: goals.Lifecycle, ID: "next", Key: "end", Fields: goals.Document{"status": "achieved", "relationship_disposition": "detach"}}
	if g := write(t, s, call, w); g["is_active"] != false || g["ended_at"] == nil {
		t.Fatalf("lifecycle = %v", g)
	}
	for _, path := range []string{"action_items/task", "workstreams/thread"} {
		doc, err := b.Raw.Doc("users/owner/" + path).Get(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		if doc.Data()["goal_id"] != nil {
			t.Errorf("%s still linked", path)
		}
	}
}

func TestScoresUseDueDayAndCreatedWeek(t *testing.T) {
	t.Parallel()
	b, s, call := fixture(t)
	seed(t, b, "", goals.Document{"time_zone": "America/Los_Angeles"})
	day := time.Date(2026, 1, 1, 12, 0, 0, 0, time.UTC)
	seed(t, b, "/action_items/due", goals.Document{"due_at": day, "created_at": day.AddDate(0, 0, -7), "completed": true})
	seed(t, b, "/action_items/done", goals.Document{"due_at": day, "created_at": day.AddDate(0, 0, -7), "completed": true})
	seed(t, b, "/action_items/open", goals.Document{"due_at": day, "created_at": day.AddDate(0, 0, -7), "completed": false})
	seed(t, b, "/action_items/weekly", goals.Document{"created_at": day.AddDate(0, 0, -6), "completed": false})
	seed(t, b, "/action_items/deleted", goals.Document{"due_at": day, "created_at": day, "deleted": true, "completed": true})
	for id, mark := range map[string]goals.Document{
		"flag": {"pre_pairing_quarantined": true}, "both": {"pre_pairing_quarantined": true, "deleted": true}, "reason": {"home_hidden_reason": "pre_account_untrusted_capture"},
		"hidden": {"hidden": true, "suppressed": true},
	} {
		mark["due_at"], mark["created_at"], mark["completed"] = day, day, false
		seed(t, b, "/action_items/"+id, mark)
	}
	daily, ok := read(t, s, call, goals.Read{Operation: goals.DailyScore}).(goals.Document)
	if !ok || daily["date"] != "2026-01-01" || daily["total_tasks"] != int64(3) || daily["score"] != 67 {
		t.Fatalf("daily = %v", daily)
	}
	value := read(t, s, call, goals.Read{Operation: goals.Scores})
	got, ok := value.(goals.Document)
	if !ok {
		t.Fatalf("scores = %v", value)
	}
	for key, want := range map[string]float64{"daily": 66.7, "weekly": 0, "overall": 50} {
		bucket, ok := got[key].(goals.Document)
		if !ok || bucket["score"] != want {
			t.Errorf("%s = %v, want score %v", key, got[key], want)
		}
	}
	if got["default_tab"] != "daily" {
		t.Errorf("tab = %v", got["default_tab"])
	}
}

func TestDeletionRefusesFencedReadAndWrite(t *testing.T) {
	t.Parallel()
	b, s, call := fixture(t)
	seed(t, b, "/goals/g1", goals.Document{"is_active": true})
	b.Mark(t, "owner", goals.Document{"wipe_status": "pending"})
	for _, op := range []goals.Query{goals.Get, goals.DailyScore, goals.Scores} {
		_, err := s.Read(t.Context(), call, goals.Read{Operation: op, ID: "g1"})
		if !errors.Is(err, docstore.ErrOwnerDeleting) {
			t.Fatalf("deletion error = %v", err)
		}
	}
	_, err := s.Write(t.Context(), call, goals.Write{Operation: goals.Delete, ID: "g1"})
	if !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("deletion error = %v", err)
	}
}

func TestMalformedGoalUsesMicrosecondClock(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	now := time.Date(2026, 1, 1, 0, 0, 0, 123456789, time.UTC)
	s := New(b.Store, clock.Fixed{T: now}, func() string { return "unused" }, nil)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	seed(t, b, "/goals/legacy", goals.Document{"created_at": "invalid"})
	value := read(t, s, call, goals.Read{Operation: goals.Get, ID: "legacy"})
	row, ok := value.(goals.Document)
	if !ok || row["created_at"] != now.Truncate(time.Microsecond) || row["updated_at"] != row["created_at"] {
		t.Fatalf("fallback dates = %v", value)
	}
}

func TestHorizonCoercionIsLimitedToSingleGoalRead(t *testing.T) {
	t.Parallel()
	b, s, call := fixture(t)
	const epoch = int64(1798761600)
	seed(t, b, "/goals/g", goals.Document{"title": "Walk", "is_active": true, "horizon_at": epoch})
	rows, ok := read(t, s, call, goals.Read{Operation: goals.List}).([]goals.Document)
	if !ok || len(rows) != 1 || rows[0]["horizon_at"] != epoch {
		t.Fatalf("list changed the stored horizon: %v", rows)
	}
	for _, raw := range []any{epoch, "1798761600", "2027-01-05T06:07"} {
		if _, parsed := goals.DateTime(raw); parsed {
			t.Errorf("shared goal parser unexpectedly accepted %v", raw)
		}
	}
}

// backend/database/goals.py get_all_goals and get_user_goal sort by
// _coerce_created_at (only stored timestamps count). Only afterwards did
// the Python handlers call
// normalize_goal_response in backend/utils/goals_response.py. A legacy
// date can look newer in the response without moving up the list.
func TestGoalCreationOrderBeforeResponseNormalization(t *testing.T) {
	t.Parallel()
	b, s, call := fixture(t)
	base := time.Date(2025, 1, 1, 0, 0, 0, 0, time.UTC)
	for id, data := range map[string]goals.Document{
		"a-string":  {"created_at": "2025-02-01T00:00:00Z"},
		"b-missing": {"updated_at": base.Add(24 * time.Hour)},
		"c-old":     {"created_at": base},
		"d-new":     {"created_at": base.Add(time.Microsecond)},
		"e-ended":   {"created_at": base.Add(48 * time.Hour), "status": "achieved"},
	} {
		data["title"], data["is_active"] = id, true
		seed(t, b, "/goals/"+id, data)
	}

	type result struct {
		id      string
		created time.Time
		active  bool
	}
	active := []result{
		{"d-new", base.Add(time.Microsecond), true},
		{"c-old", base, true},
		{"a-string", base.AddDate(0, 1, 0), true},
		{"b-missing", base.Add(24 * time.Hour), true},
	}
	for _, includeEnded := range []bool{false, true} {
		want := active
		if includeEnded {
			want = append([]result{{"e-ended", base.Add(48 * time.Hour), false}}, active...)
		}
		rows, ok := read(t, s, call, goals.Read{Operation: goals.List, IncludeEnded: includeEnded}).([]goals.Document)
		if !ok || len(rows) != len(want) {
			t.Fatalf("include_ended=%t: got %d goals, want %d", includeEnded, len(rows), len(want))
		}
		for i, row := range rows {
			w := want[i]
			if row["id"] != w.id || row["created_at"] != w.created || row["is_active"] != w.active {
				t.Errorf("include_ended=%t: goal %d = %v %v %v, want %s %v %t",
					includeEnded, i, row["id"], row["created_at"], row["is_active"], w.id, w.created, w.active)
			}
		}
	}
	current, ok := read(t, s, call, goals.Read{Operation: goals.Current}).(goals.Document)
	if !ok || current["id"] != "a-string" {
		t.Errorf("current = %v, want a-string", current["id"])
	}
}

func TestGoalDetailLeavesHiddenTasksOut(t *testing.T) {
	t.Parallel()
	b, s, call := fixture(t)
	seed(t, b, "/goals/g", goals.Document{"title": "Walk", "status": "background", "is_active": false})
	for id, mark := range map[string]goals.Document{
		"flag": {"pre_pairing_quarantined": true}, "reason": {"home_hidden_reason": "pre_account_untrusted_capture"},
		"gone": {"deleted": true}, "shown": {},
	} {
		mark["description"], mark["status"], mark["completed"], mark["goal_id"] = id, "active", false, "g"
		seed(t, b, "/action_items/"+id, mark)
	}
	detail, ok := read(t, s, call, goals.Read{Operation: goals.Detail, ID: "g"}).(goals.Document)
	if !ok {
		t.Fatal(detail)
	}
	tasks, ok := detail["tasks"].([]goals.Document)
	if !ok || len(tasks) != 1 || tasks[0]["id"] != "shown" {
		t.Fatalf("tasks = %v", detail["tasks"])
	}
}
