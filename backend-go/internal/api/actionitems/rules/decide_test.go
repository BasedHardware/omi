package rules_test

import (
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
)

func TestAdmitDecidesAccessToOneRow(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name  string
		found bool
		row   rules.Fields
		want  rules.Access
	}{
		{name: "a row that does not exist is missing", want: rules.AccessMissing},
		{name: "a soft-deleted row is missing", found: true, row: rules.Fields{"deleted": true}, want: rules.AccessMissing},
		{name: "a soft-deleted locked row is missing, never payable", found: true, row: rules.Fields{"deleted": true, "is_locked": true}, want: rules.AccessMissing},
		{name: "a locked row needs a paid plan", found: true, row: rules.Fields{"is_locked": true}, want: rules.AccessLocked},
		{name: "a quarantined row is missing", found: true, row: rules.Fields{"pre_pairing_quarantined": true}, want: rules.AccessMissing},
		{name: "a row with the quarantine reason is missing", found: true, row: rules.Fields{"home_hidden_reason": "pre_account_untrusted_capture"}, want: rules.AccessMissing},
		{name: "a hidden locked row is missing, never payable", found: true, row: rules.Fields{"hidden": true, "is_locked": true}, want: rules.AccessMissing},
		{name: "a suppressed row is missing", found: true, row: rules.Fields{"suppressed": true}, want: rules.AccessMissing},
		{name: "only the boolean true and the one reason hide a row", found: true, row: rules.Fields{"pre_pairing_quarantined": false, "home_hidden_reason": "other", "hidden": "true", "suppressed": int64(1)}, want: rules.AccessAllowed},
		{name: "deleted false does not hide a row", found: true, row: rules.Fields{"deleted": false}, want: rules.AccessAllowed},
		{name: "an ordinary row is allowed", found: true, row: rules.Fields{"description": "x"}, want: rules.AccessAllowed},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := rules.Admit(tc.found, tc.row); got != tc.want {
				t.Errorf("Admit = %d, want %d", got, tc.want)
			}
		})
	}
}

func TestAffectsReminderIsTrueOnlyForFieldsTheReminderWasArmedFrom(t *testing.T) {
	t.Parallel()
	for _, name := range []string{"completed", "status", "deleted", "due_at", "description"} {
		if !rules.AffectsReminder(rules.Fields{name: nil}) {
			t.Errorf("a write that names %s must resend the reminder", name)
		}
	}
	if rules.AffectsReminder(rules.Fields{"sort_order": int64(1), "priority": "high", "updated_at": nil}) {
		t.Error("a reorder or priority change must not resend the reminder")
	}
}

func TestReminderForSchedulesOnlyAnOpenDatedTask(t *testing.T) {
	t.Parallel()
	due := at("2026-12-24T09:00:00Z")
	cases := []struct {
		name     string
		row      rules.Fields
		schedule bool
	}{
		{name: "an open dated task is scheduled", row: rules.Fields{"description": "x", "due_at": due, "status": "active", "completed": false}, schedule: true},
		{name: "an old row with no status is scheduled", row: rules.Fields{"description": "x", "due_at": due}, schedule: true},
		{name: "an undated task is cancelled", row: rules.Fields{"status": "active"}},
		{name: "a completed task is cancelled", row: rules.Fields{"due_at": due, "completed": true, "status": "completed"}},
		{name: "a cancelled task is cancelled", row: rules.Fields{"due_at": due, "status": "cancelled"}},
		{name: "a superseded task is cancelled", row: rules.Fields{"due_at": due, "status": "superseded"}},
		{name: "a soft-deleted task is cancelled", row: rules.Fields{"due_at": due, "deleted": true}},
		{name: "a task that is gone is cancelled", row: nil},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got := rules.ReminderFor(tc.row)
			if got.Schedule != tc.schedule {
				t.Fatalf("schedule = %v, want %v", got.Schedule, tc.schedule)
			}
			if tc.schedule && (!got.DueAt.Equal(due) || got.Description != "x") {
				t.Errorf("reminder = %+v", got)
			}
		})
	}
}

func TestEffectsOfNamesEveryDerivedStoreAMutationCanLeaveStale(t *testing.T) {
	t.Parallel()
	known := rules.Effects()
	for _, mutation := range rules.Mutations() {
		for _, effect := range rules.EffectsOf(mutation) {
			if !slices.Contains(known, effect) {
				t.Errorf("mutation %d names an undeclared effect %q", mutation, effect)
			}
		}
	}
	has := func(m rules.Mutation, e rules.Effect) bool { return slices.Contains(rules.EffectsOf(m), e) }
	if !has(rules.MutationCreate, rules.EffectTaskSync) || has(rules.MutationCreateBatch, rules.EffectTaskSync) {
		t.Error("only a single create starts the task sync; a batch create does not")
	}
	if !has(rules.MutationToggle, rules.EffectShareCompletion) || has(rules.MutationUpdate, rules.EffectShareCompletion) {
		t.Error("only the completion toggle notifies the sharer")
	}
	if !has(rules.MutationDelete, rules.EffectReminder) {
		t.Error("delete must cancel the reminder")
	}
	if len(rules.EffectsOf(rules.MutationReorder)) != 0 {
		t.Error("a reorder leaves no derived store stale")
	}
}

func TestReceiptIsDetailedOnlyWhenSomeIDWasNotUpdated(t *testing.T) {
	t.Parallel()
	if (rules.Receipt{Updated: []string{"a", "b"}}).Detailed() {
		t.Error("a fully successful batch must answer with the short body")
	}
	for name, receipt := range map[string]rules.Receipt{
		"missing": {Missing: []string{"x"}}, "noop": {Noop: []string{"x"}}, "locked": {Locked: []string{"x"}},
	} {
		if !receipt.Detailed() {
			t.Errorf("a receipt with a %s id must carry the id lists", name)
		}
	}
	if got := (rules.Receipt{Locked: []string{"c", "a", "b"}}).SortedLocked(); !slices.Equal(got, []string{"a", "b", "c"}) {
		t.Errorf("locked ids = %v, want ascending", got)
	}
}

func TestClassifyClientTreatsOnlyTheExactStaleBuildAsHot(t *testing.T) {
	t.Parallel()
	cases := map[string]string{
		"omi-windows/1.0.0":                         rules.ClientStaleWindows,
		"Mozilla/5.0 omi-windows/1.0.0 Electron/30": rules.ClientStaleWindows,
		"omi-windows/1.0.0.1":                       rules.ClientStaleWindows,
		"omi-windows/1.0.01":                        rules.ClientWindows,
		"omi-windows/1.0.35":                        rules.ClientWindows,
		"xomi-windows/1.0.0":                        rules.ClientWindows,
		"omi-ios/1.0.0 windows":                     rules.ClientOther,
		"":                                          rules.ClientOther,
	}
	for agent, want := range cases {
		if got := rules.ClassifyClient(agent); got != want {
			t.Errorf("ClassifyClient(%q) = %s, want %s", agent, got, want)
		}
	}
}

func TestIfNoneMatchComparesWeakly(t *testing.T) {
	t.Parallel()
	const etag = `W/"abc"`
	cases := []struct {
		name   string
		header string
		want   bool
	}{
		{name: "no header never matches", header: "", want: false},
		{name: "the same weak tag matches", header: `W/"abc"`, want: true},
		{name: "the strong form of the tag matches", header: `"abc"`, want: true},
		{name: "a star matches anything", header: "*", want: true},
		{name: "one of several tags matches", header: `"zzz" , W/"abc"`, want: true},
		{name: "a different tag does not match", header: `W/"abd"`, want: false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := rules.IfNoneMatch(tc.header, etag); got != tc.want {
				t.Errorf("IfNoneMatch(%q) = %v, want %v", tc.header, got, tc.want)
			}
		})
	}
}

func TestJudgeShareDecidesWhetherAShareCanBeAccepted(t *testing.T) {
	t.Parallel()
	open, locked, gone := rules.Fields{"description": "x"}, rules.Fields{"is_locked": true}, rules.Fields{"deleted": true}
	hidden := rules.Fields{"hidden": true, "is_locked": true}
	cases := []struct {
		name     string
		rows     []rules.Fields
		want     rules.ShareVerdict
		eligible []int
	}{
		{name: "every shared task was deleted", rows: []rules.Fields{nil, gone}, want: rules.ShareGone},
		{name: "a hidden task counts as deleted", rows: []rules.Fields{hidden}, want: rules.ShareGone},
		{name: "a hidden task is not copied", rows: []rules.Fields{hidden, open}, want: rules.ShareAcceptable, eligible: []int{1}},
		{name: "the tasks exist but all are locked", rows: []rules.Fields{locked, gone}, want: rules.ShareLocked},
		{name: "only the unlocked existing tasks are copied", rows: []rules.Fields{locked, open, nil, open}, want: rules.ShareAcceptable, eligible: []int{1, 3}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			taskIDs := make([]string, len(tc.rows))
			verdict, eligible := rules.JudgeShare(taskIDs, tc.rows)
			if verdict != tc.want || !slices.Equal(eligible, tc.eligible) {
				t.Errorf("verdict = %d eligible = %v, want %d %v", verdict, eligible, tc.want, tc.eligible)
			}
		})
	}
}

func TestCompletionNoticeShortensALongTitleToSixtyCharacters(t *testing.T) {
	t.Parallel()
	title, body := rules.CompletionNotice("Ada", "Call Sam")
	if title != "Task completed" || body != "Ada completed: Call Sam" {
		t.Errorf("notice = %q / %q", title, body)
	}
	long := ""
	for range 61 {
		long += "x"
	}
	_, body = rules.CompletionNotice("Ada", long)
	if want := "Ada completed: " + long[:57] + "..."; body != want {
		t.Errorf("body = %q, want %q", body, want)
	}
}
