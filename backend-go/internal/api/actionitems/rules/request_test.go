package rules_test

import (
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
)

// first returns "loc.joined:type" of the first violation, or "" when there is none.
func first(errs []rules.Violation) string {
	if len(errs) == 0 {
		return ""
	}
	return strings.Join(errs[0].Loc, ".") + ":" + errs[0].Type
}

func TestParseCreateAppliesTheCreateContract(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name  string
		body  string
		want  string
		check func(*testing.T, rules.Draft)
	}{
		{
			name: "a description alone is an open task owned by the user from the manual source",
			body: `{"description":"Buy milk"}`,
			check: func(t *testing.T, d rules.Draft) {
				t.Helper()
				if d.Status != "active" || d.Completed || d.Owner != "user" || d.Source != "manual" || d.Description != "Buy milk" {
					t.Errorf("draft = %+v", d)
				}
			},
		},
		{
			name: "completed true derives the completed status",
			body: `{"description":"x","completed":true}`,
			check: func(t *testing.T, d rules.Draft) {
				t.Helper()
				if d.Status != "completed" || !d.Completed {
					t.Errorf("draft = %+v", d)
				}
			},
		},
		{
			name: "an unknown historical field is ignored",
			body: `{"description":"x","legacy_field":{"a":1}}`,
		},
		{
			name: "an instant due supplies due_at",
			body: `{"description":"x","due":{"kind":"instant","instant":"2026-12-24T10:00:00+01:00","timezone":"Europe/Paris"}}`,
			check: func(t *testing.T, d rules.Draft) {
				t.Helper()
				if d.DueAt == nil || !d.DueAt.Equal(at("2026-12-24T09:00:00Z")) {
					t.Errorf("due_at = %v", d.DueAt)
				}
			},
		},
		{name: "the body must be JSON", body: `{`, want: "body:json_invalid"},
		{name: "the body must be an object", body: `[]`, want: "body:model_attributes_type"},
		{name: "description is required", body: `{}`, want: "body.description:missing"},
		{name: "description must be text", body: `{"description":5}`, want: "body.description:string_type"},
		{name: "description may not be empty", body: `{"description":""}`, want: "body.description:string_too_short"},
		{name: "description is at most 4096 characters", body: `{"description":"` + strings.Repeat("a", 4097) + `"}`, want: "body.description:string_too_long"},
		{name: "status is a closed set", body: `{"description":"x","status":"paused"}`, want: "body.status:enum"},
		{name: "owner is a closed set", body: `{"description":"x","owner":"team"}`, want: "body.owner:enum"},
		{name: "owner may not be null", body: `{"description":"x","owner":null}`, want: "body.owner:enum"},
		{name: "priority is a closed set", body: `{"description":"x","priority":"urgent"}`, want: "body.priority:enum"},
		{name: "indent level is at most three", body: `{"description":"x","indent_level":4}`, want: "body.indent_level:less_than_equal"},
		{name: "indent level is at least zero", body: `{"description":"x","indent_level":-1}`, want: "body.indent_level:greater_than_equal"},
		{name: "sort order must be a whole number", body: `{"description":"x","sort_order":1.5}`, want: "body.sort_order:int_parsing"},
		{name: "due confidence is at most one", body: `{"description":"x","due_confidence":1.2}`, want: "body.due_confidence:less_than_equal"},
		{name: "due_at must carry an offset", body: `{"description":"x","due_at":"2026-12-24T10:00:00"}`, want: "body.due_at:timezone_aware"},
		{name: "due_at must be a date", body: `{"description":"x","due_at":"soon"}`, want: "body.due_at:datetime_from_date_parsing"},
		{name: "a goal id uses the stable-id alphabet", body: `{"description":"x","goal_id":"g/1"}`, want: "body.goal_id:string_pattern_mismatch"},
		{name: "a conversation id uses the stable-id alphabet", body: `{"description":"x","conversation_id":"../x"}`, want: "body.conversation_id:string_pattern_mismatch"},
		{name: "completed must agree with status", body: `{"description":"x","status":"active","completed":true}`, want: "body:value_error"},
		{name: "a date due cannot carry due_at", body: `{"description":"x","due_at":"2026-12-24T10:00:00Z","due":{"kind":"date","date":"2026-12-24","timezone":"UTC"}}`, want: "body:value_error"},
		{name: "an instant due must agree with due_at", body: `{"description":"x","due_at":"2026-12-25T10:00:00Z","due":{"kind":"instant","instant":"2026-12-24T10:00:00Z","timezone":"UTC"}}`, want: "body:value_error"},
		{name: "a due timezone must be a real zone", body: `{"description":"x","due":{"kind":"date","date":"2026-12-24","timezone":"Mars/Olympus"}}`, want: "body.due:value_error"},
		{name: "an unresolved due needs a reason", body: `{"description":"x","due":{"kind":"unresolved"}}`, want: "body.due:value_error"},
		{name: "device-local evidence needs a device id", body: `{"description":"x","provenance":[{"kind":"conversation","id":"c1","scope":"device_local"}]}`, want: "body.provenance:value_error"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			draft, errs := rules.ParseCreate([]byte(tc.body), "body")
			if got := first(errs); got != tc.want {
				t.Fatalf("violation = %q, want %q", got, tc.want)
			}
			if tc.check != nil {
				tc.check(t, draft)
			}
		})
	}
}

func TestParseCreateBatchValidatesEveryItemAndLocatesTheBadOne(t *testing.T) {
	t.Parallel()
	drafts, errs := rules.ParseCreateBatch([]byte(`[{"description":"a"},{"description":"b","completed":true}]`), "body")
	if len(errs) != 0 || len(drafts) != 2 || drafts[1].Status != "completed" {
		t.Fatalf("drafts = %+v errs = %+v", drafts, errs)
	}
	if _, errs = rules.ParseCreateBatch([]byte(`[{"description":"a"},{}]`), "body"); first(errs) != "body.1.description:missing" {
		t.Errorf("violation = %q", first(errs))
	}
	if _, errs = rules.ParseCreateBatch([]byte(`{"description":"a"}`), "body"); first(errs) != "body:list_type" {
		t.Errorf("violation = %q", first(errs))
	}
	if drafts, errs = rules.ParseCreateBatch([]byte(`[]`), "body"); len(errs) != 0 || len(drafts) != 0 {
		t.Errorf("an empty batch is valid; got %v %v", drafts, errs)
	}
}

func TestParseUpdateAppliesTheUpdateContract(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name  string
		body  string
		want  string
		keys  []string
		check func(*testing.T, rules.Change)
	}{
		{
			name: "only the fields the client sent are patched",
			body: `{"description":"  New title  ","unknown":1}`,
			keys: []string{"description"},
			check: func(t *testing.T, c rules.Change) {
				t.Helper()
				if c.Patch["description"] != "New title" || c.Completes || c.Lifecycle {
					t.Errorf("change = %+v", c)
				}
			},
		},
		{
			name: "completed true derives status and marks the request as completing",
			body: `{"completed":true}`,
			keys: []string{"completed", "status"},
			check: func(t *testing.T, c rules.Change) {
				t.Helper()
				if !c.Completes || !c.Lifecycle || c.Patch["status"] != "completed" {
					t.Errorf("change = %+v", c)
				}
			},
		},
		{
			name: "a cancelled status names the lifecycle without completing",
			body: `{"status":"cancelled"}`,
			keys: []string{"completed", "status"},
			check: func(t *testing.T, c rules.Change) {
				t.Helper()
				if c.Completes || !c.Lifecycle || c.Patch["completed"] != false {
					t.Errorf("change = %+v", c)
				}
			},
		},
		{
			name: "a null goal clears the link",
			body: `{"goal_id":null}`,
			keys: []string{"goal_id"},
			check: func(t *testing.T, c rules.Change) {
				t.Helper()
				if value, present := c.Patch["goal_id"]; !present || value != nil {
					t.Errorf("goal_id = %#v present=%v", value, present)
				}
			},
		},
		{
			name: "clear_due_at clears the due time",
			body: `{"clear_due_at":true}`,
			keys: []string{"due_at"},
		},
		{
			name: "clear_due_at false alone is accepted and patches nothing",
			body: `{"clear_due_at":false}`,
			keys: []string{},
		},
		{name: "a request that names no known field is refused", body: `{"unknown":1}`, want: "body:value_error"},
		{name: "an empty object is refused", body: `{}`, want: "body:value_error"},
		{name: "description may not be null", body: `{"description":null}`, want: "body:value_error"},
		{name: "completed may not be null", body: `{"completed":null}`, want: "body:value_error"},
		{name: "sort order may not be null", body: `{"sort_order":null}`, want: "body:value_error"},
		{name: "a blank description is refused", body: `{"description":"   "}`, want: "body:value_error"},
		{name: "completed must agree with status", body: `{"status":"completed","completed":false}`, want: "body:value_error"},
		{name: "indent level is at most three", body: `{"indent_level":9}`, want: "body.indent_level:less_than_equal"},
		{name: "status is a closed set", body: `{"status":"paused"}`, want: "body.status:enum"},
		{name: "due_at must carry an offset", body: `{"due_at":"2026-12-24T10:00:00"}`, want: "body.due_at:timezone_aware"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			change, errs := rules.ParseUpdate([]byte(tc.body), "body")
			if got := first(errs); got != tc.want {
				t.Fatalf("violation = %q, want %q", got, tc.want)
			}
			if tc.keys != nil && !slices.Equal(keys(change.Patch), tc.keys) {
				t.Errorf("patched fields = %v, want %v", keys(change.Patch), tc.keys)
			}
			if tc.check != nil {
				tc.check(t, change)
			}
		})
	}
}

func TestUpdatePatchStampsCompletionOnlyWhenTheRequestNamesTheLifecycle(t *testing.T) {
	t.Parallel()
	now := at("2026-12-10T22:00:00Z")
	patch := func(body string) rules.Fields {
		change, errs := rules.ParseUpdate([]byte(body), "body")
		if len(errs) != 0 {
			t.Fatalf("ParseUpdate(%s): %+v", body, errs)
		}
		return rules.UpdatePatch(change, now)
	}
	if got := patch(`{"completed":true}`); got["completed_at"] != now {
		t.Errorf("completing must stamp the completion time, got %#v", got["completed_at"])
	}
	if value, present := patch(`{"status":"active"}`)["completed_at"]; !present || value != nil {
		t.Errorf("reopening must clear the completion time, got %#v present=%v", value, present)
	}
	if _, present := patch(`{"description":"x"}`)["completed_at"]; present {
		t.Error("a rename must not touch the completion time")
	}
	if got := patch(`{"due_at":"2026-12-24T10:00:00Z"}`); got["due"] != nil || len(got) != 2 {
		t.Errorf("setting due_at must clear due, got %#v", got)
	}
}

func TestLinksOfReportsTheLinksAWriteLeaves(t *testing.T) {
	t.Parallel()
	current := rules.Fields{"goal_id": "g1", "workstream_id": "w1"}
	goal, workstream, touched := rules.LinksOf(current, rules.Fields{"description": "x"})
	if touched || goal == nil || *goal != "g1" || workstream == nil || *workstream != "w1" {
		t.Errorf("untouched links = %v %v %v", goal, workstream, touched)
	}
	goal, workstream, touched = rules.LinksOf(current, rules.Fields{"goal_id": nil})
	if !touched || goal != nil || workstream == nil || *workstream != "w1" {
		t.Errorf("cleared goal = %v %v %v", goal, workstream, touched)
	}
}

func TestBatchRequestParsersApplyTheirBounds(t *testing.T) {
	t.Parallel()
	many := func(n int, item string) string {
		return "[" + strings.TrimSuffix(strings.Repeat(item+",", n), ",") + "]"
	}
	reorder, errs := rules.ParseReorder([]byte(`{"items":[{"id":"a","sort_order":3},{"id":"b"}]}`), "body")
	if len(errs) != 0 || len(reorder) != 2 || *reorder[0].SortOrder != 3 || reorder[1].SortOrder != nil {
		t.Fatalf("reorder = %+v errs = %+v", reorder, errs)
	}
	cases := []struct {
		name string
		got  func() []rules.Violation
		want string
	}{
		{name: "a reorder needs its items", got: func() []rules.Violation { _, e := rules.ParseReorder([]byte(`{}`), "body"); return e }, want: "body.items:missing"},
		{name: "a reorder takes at most 500 entries", got: func() []rules.Violation {
			_, e := rules.ParseReorder([]byte(`{"items":`+many(501, `{"id":"a"}`)+`}`), "body")
			return e
		}, want: "body.items:too_long"},
		{name: "a reorder entry needs an id", got: func() []rules.Violation {
			_, e := rules.ParseReorder([]byte(`{"items":[{"sort_order":1}]}`), "body")
			return e
		}, want: "body.items.0.id:missing"},
		{name: "a reorder indent level is at most three", got: func() []rules.Violation {
			_, e := rules.ParseReorder([]byte(`{"items":[{"id":"a","indent_level":4}]}`), "body")
			return e
		}, want: "body.items.0.indent_level:less_than_equal"},
		{name: "a sync batch takes at most 100 entries", got: func() []rules.Violation {
			_, e := rules.ParseSync([]byte(`{"items":`+many(101, `{"id":"a"}`)+`}`), "body")
			return e
		}, want: "body.items:too_long"},
		{name: "a batch delete needs at least one id", got: func() []rules.Violation { _, e := rules.ParseDeleteIDs([]byte(`{"ids":[]}`), "body"); return e }, want: "body.ids:too_short"},
		{name: "a batch delete id must be text", got: func() []rules.Violation { _, e := rules.ParseDeleteIDs([]byte(`{"ids":[7]}`), "body"); return e }, want: "body.ids.0:string_type"},
		{name: "a share takes at most 20 tasks", got: func() []rules.Violation {
			_, e := rules.ParseShare([]byte(`{"task_ids":`+many(21, `"a"`)+`}`), "body")
			return e
		}, want: "body.task_ids:too_long"},
		{name: "an accept needs its token", got: func() []rules.Violation { _, e := rules.ParseAccept([]byte(`{}`), "body"); return e }, want: "body.token:missing"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := first(tc.got()); got != tc.want {
				t.Errorf("violation = %q, want %q", got, tc.want)
			}
		})
	}
}

func TestParseSyncKeepsAnExplicitNullDueDateDistinctFromAnAbsentOne(t *testing.T) {
	t.Parallel()
	entries, errs := rules.ParseSync([]byte(`{"items":[{"id":"a","due_at":null},{"id":"b"},{"id":"c","due_at":"2026-12-24T09:00:00","completed":true}]}`), "body")
	if len(errs) != 0 || len(entries) != 3 {
		t.Fatalf("entries = %+v errs = %+v", entries, errs)
	}
	if !entries[0].DueAtSet || entries[0].DueAt != nil {
		t.Errorf("an explicit null must clear the due date: %+v", entries[0])
	}
	if entries[1].DueAtSet {
		t.Errorf("an absent due_at must leave the due date alone: %+v", entries[1])
	}
	if entries[2].DueAt == nil || !entries[2].DueAt.Equal(at("2026-12-24T09:00:00Z")) || entries[2].Completed == nil || !*entries[2].Completed {
		t.Errorf("a bare instant is UTC: %+v", entries[2])
	}
}
