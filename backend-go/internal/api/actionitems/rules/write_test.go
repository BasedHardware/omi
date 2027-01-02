package rules_test

import (
	"slices"
	"sort"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
)

func keys(f rules.Fields) []string {
	out := make([]string, 0, len(f))
	for name := range f {
		out = append(out, name)
	}
	sort.Strings(out)
	return out
}

func TestCreateFieldsWritesExactlyTheFieldsPythonWrites(t *testing.T) {
	t.Parallel()
	now := at("2026-12-10T22:00:00.123456789Z")
	stamped := now.Truncate(time.Microsecond)
	text := func(s string) *string { return &s }
	instant := at("2026-12-24T09:00:00Z")
	cases := []struct {
		name  string
		draft rules.Draft
		stamp rules.Stamp
		want  []string
		check func(*testing.T, rules.Fields)
	}{
		{
			name:  "a minimal create writes the defaults, both timestamps and the account generation",
			draft: rules.Draft{Description: "Buy milk", Status: "active", Owner: "user", Source: "manual"},
			stamp: rules.Stamp{Now: now},
			want: []string{
				"account_generation", "completed", "created_at", "description", "exported", "indent_level",
				"is_locked", "owner", "provenance", "sort_order", "source", "status", "updated_at",
			},
			check: func(t *testing.T, f rules.Fields) {
				t.Helper()
				if f["created_at"] != stamped || f["updated_at"] != stamped {
					t.Errorf("timestamps = %v / %v, want the one clock reading at microsecond precision", f["created_at"], f["updated_at"])
				}
				if f["account_generation"] != int64(0) || f["completed"] != false {
					t.Errorf("generation %v completed %v", f["account_generation"], f["completed"])
				}
			},
		},
		{
			name:  "a completed create stamps its completion time",
			draft: rules.Draft{Description: "Done", Status: "completed", Completed: true, Owner: "user", Source: "manual"},
			stamp: rules.Stamp{Now: now, AccountGeneration: 3},
			want: []string{
				"account_generation", "completed", "completed_at", "created_at", "description", "exported",
				"indent_level", "is_locked", "owner", "provenance", "sort_order", "source", "status", "updated_at",
			},
			check: func(t *testing.T, f rules.Fields) {
				t.Helper()
				if f["completed_at"] != stamped || f["account_generation"] != int64(3) {
					t.Errorf("completed_at %v generation %v", f["completed_at"], f["account_generation"])
				}
			},
		},
		{
			name:  "a retry key is stored so a later create can find the row",
			draft: rules.Draft{Description: "x", Status: "active", Owner: "user", Source: "manual"},
			stamp: rules.Stamp{Now: now, IdempotencyKey: "key-1"},
			want: []string{
				"account_generation", "completed", "created_at", "description", "exported", "idempotency_key",
				"indent_level", "is_locked", "owner", "provenance", "sort_order", "source", "status", "updated_at",
			},
		},
		{
			name: "a date due writes due and a null due_at",
			draft: rules.Draft{
				Description: "x", Status: "active", Owner: "user", Source: "manual",
				Due: &rules.Due{Kind: "date", Date: text("2026-12-24"), Timezone: text("UTC")},
			},
			stamp: rules.Stamp{Now: now},
			want: []string{
				"account_generation", "completed", "created_at", "description", "due", "due_at", "exported",
				"indent_level", "is_locked", "owner", "provenance", "sort_order", "source", "status", "updated_at",
			},
			check: func(t *testing.T, f rules.Fields) {
				t.Helper()
				if f["due_at"] != nil {
					t.Errorf("due_at = %v, want null", f["due_at"])
				}
				due, ok := f["due"].(map[string]any)
				if !ok || len(due) != 7 || due["instant"] != nil {
					t.Errorf("stored due = %#v, want all seven keys with a null instant", f["due"])
				}
			},
		},
		{
			name: "an instant due supplies due_at",
			draft: rules.Draft{
				Description: "x", Status: "active", Owner: "user", Source: "manual", DueAt: &instant,
				Due: &rules.Due{Kind: "instant", Instant: &instant, Timezone: text("UTC")},
			},
			stamp: rules.Stamp{Now: now},
			check: func(t *testing.T, f rules.Fields) {
				t.Helper()
				if f["due_at"] != instant {
					t.Errorf("due_at = %v, want the due instant", f["due_at"])
				}
			},
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got := rules.CreateFields(tc.draft, tc.stamp)
			if tc.want != nil && !slices.Equal(keys(got), tc.want) {
				t.Errorf("fields = %v\n   want %v", keys(got), tc.want)
			}
			if tc.check != nil {
				tc.check(t, got)
			}
		})
	}
}

func TestSharedCopyFieldsCopiesOnlyTheTitleAndDueTimeAndRecordsTheSharer(t *testing.T) {
	t.Parallel()
	got := rules.SharedCopyFields(rules.SharedCopy{
		Description: "Call Sam", Token: "tok", SenderUID: "uid-test-sender", SenderName: "Ada", OriginalTaskID: "orig",
	}, rules.Stamp{Now: at("2026-12-10T22:00:00Z"), AccountGeneration: 2})
	want := []string{
		"account_generation", "completed", "created_at", "description", "due_at", "indent_level", "owner",
		"provenance", "shared_from", "sort_order", "source", "status", "updated_at",
	}
	if !slices.Equal(keys(got), want) {
		t.Fatalf("fields = %v\n   want %v", keys(got), want)
	}
	shared, ok := got["shared_from"].(map[string]any)
	if !ok || shared["sender_uid"] != "uid-test-sender" || shared["original_task_id"] != "orig" || shared["token"] != "tok" {
		t.Errorf("shared_from = %#v", got["shared_from"])
	}
	if got["completed"] != false || got["due_at"] != nil || got["owner"] != "unknown" || got["source"] != "legacy" {
		t.Errorf("copy = %#v", got)
	}
}

func TestPreparePatchKeepsDueAndLifecycleConsistent(t *testing.T) {
	t.Parallel()
	instant := at("2026-12-24T10:00:00+01:00")
	cases := []struct {
		name string
		in   rules.Fields
		want rules.Fields
	}{
		{
			name: "setting due_at without due clears due",
			in:   rules.Fields{"due_at": instant},
			want: rules.Fields{"due_at": at("2026-12-24T09:00:00Z"), "due": nil},
		},
		{
			name: "clearing due_at clears due too",
			in:   rules.Fields{"due_at": nil},
			want: rules.Fields{"due_at": nil, "due": nil},
		},
		{
			name: "completed alone derives the completed status",
			in:   rules.Fields{"completed": true},
			want: rules.Fields{"completed": true, "status": "completed"},
		},
		{
			name: "reopening derives the active status",
			in:   rules.Fields{"completed": false},
			want: rules.Fields{"completed": false, "status": "active"},
		},
		{
			name: "a cancelled status derives completed false",
			in:   rules.Fields{"status": "cancelled"},
			want: rules.Fields{"status": "cancelled", "completed": false},
		},
		{
			name: "a patch that names neither lifecycle field gains neither",
			in:   rules.Fields{"description": "x"},
			want: rules.Fields{"description": "x"},
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got := rules.PreparePatch(tc.in)
			if len(got) != len(tc.want) {
				t.Fatalf("patch = %#v, want %#v", got, tc.want)
			}
			for name, want := range tc.want {
				value, present := got[name]
				if !present || !sameValue(value, want) && value != want {
					t.Errorf("%s = %#v (present %v), want %#v", name, value, present, want)
				}
			}
		})
	}
}

func TestPreparePatchLetsADueValueDecideDueAt(t *testing.T) {
	t.Parallel()
	got := rules.PreparePatch(rules.Fields{"due": map[string]any{"kind": "date", "date": "2026-12-24", "timezone": "UTC"}})
	if value, present := got["due_at"]; !present || value != nil {
		t.Errorf("a date due must write a null due_at, got %#v present=%v", value, present)
	}
}

func TestUpdateDecidesWhatAPatchWrites(t *testing.T) {
	t.Parallel()
	now := at("2026-12-10T22:00:00Z")
	firstDone := at("2026-12-01T08:00:00Z")
	cases := []struct {
		name        string
		current     rules.Fields
		patch       rules.Fields
		changed     bool
		wantWritten rules.Fields
	}{
		{
			name:        "a new description is written and moves updated_at",
			current:     rules.Fields{"description": "old"},
			patch:       rules.Fields{"description": "new"},
			changed:     true,
			wantWritten: rules.Fields{"description": "new", "updated_at": now},
		},
		{
			name:    "a patch equal to the row writes nothing",
			current: rules.Fields{"description": "same", "sort_order": int64(2)},
			patch:   rules.Fields{"description": "same", "sort_order": int64(2)},
		},
		{
			name:    "a field the row does not have yet is a change even when null",
			current: rules.Fields{"description": "x"},
			patch:   rules.Fields{"goal_id": nil},
			changed: true,
		},
		{
			name:    "an integer never equals a float of the same value",
			current: rules.Fields{"sort_order": 2.0},
			patch:   rules.Fields{"sort_order": int64(2)},
			changed: true,
		},
		{
			name:    "a due time is always written: timestamps do not compare as unchanged",
			current: rules.Fields{"due_at": now, "due": nil},
			patch:   rules.Fields{"due_at": now, "due": nil},
			changed: true,
		},
		{
			name:        "marking a row exported clears its pending sync request",
			current:     rules.Fields{"exported": false, "sync_requested": true},
			patch:       rules.Fields{"exported": true},
			changed:     true,
			wantWritten: rules.Fields{"exported": true, "sync_requested": false, "updated_at": now},
		},
		{
			name:    "completing an already completed row keeps its first completion time and writes nothing",
			current: rules.Fields{"completed": true, "status": "completed", "completed_at": firstDone},
			patch:   rules.Fields{"completed": true, "status": "completed", "completed_at": now},
		},
		{
			name:        "completing an open row stamps the completion time",
			current:     rules.Fields{"completed": false, "status": "active", "completed_at": nil},
			patch:       rules.Fields{"completed": true, "status": "completed", "completed_at": now},
			changed:     true,
			wantWritten: rules.Fields{"completed": true, "status": "completed", "completed_at": now, "updated_at": now},
		},
		{
			name:    "reopening an open row with no completion time writes nothing",
			current: rules.Fields{"completed": false, "status": "active", "completed_at": nil},
			patch:   rules.Fields{"completed": false, "status": "active", "completed_at": nil},
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got := rules.Update(tc.current, tc.patch, now)
			if got.Changed != tc.changed {
				t.Fatalf("changed = %v, want %v (fields %#v)", got.Changed, tc.changed, got.Fields)
			}
			if !tc.changed && len(got.Fields) != 0 {
				t.Errorf("an unchanged patch still has fields to write: %#v", got.Fields)
			}
			if tc.wantWritten != nil {
				if len(got.Fields) != len(tc.wantWritten) {
					t.Fatalf("written = %#v, want %#v", got.Fields, tc.wantWritten)
				}
				for name, want := range tc.wantWritten {
					if got.Fields[name] != want {
						t.Errorf("written %s = %#v, want %#v", name, got.Fields[name], want)
					}
				}
			}
			for name, value := range got.Fields {
				if got.After[name] != value {
					t.Errorf("After[%s] = %#v, want the written %#v", name, got.After[name], value)
				}
			}
		})
	}
}

func TestCompletionPatchStampsOrClearsTheCompletionTime(t *testing.T) {
	t.Parallel()
	now := at("2026-12-10T22:00:00Z")
	done := rules.CompletionPatch(true, now)
	if done["completed"] != true || done["status"] != "completed" || done["completed_at"] != now {
		t.Errorf("complete = %#v", done)
	}
	open := rules.CompletionPatch(false, now)
	if value, present := open["completed_at"]; open["completed"] != false || open["status"] != "active" || !present || value != nil {
		t.Errorf("reopen = %#v", open)
	}
}

func TestReorderFieldsIsANoOpWhenAnEntryNamesNeitherField(t *testing.T) {
	t.Parallel()
	now := at("2026-12-10T22:00:00Z")
	if _, writes := rules.ReorderFields(rules.Reorder{ID: "a"}, now); writes {
		t.Error("an entry with neither field must not write")
	}
	order, indent := int64(4), int64(0)
	got, writes := rules.ReorderFields(rules.Reorder{ID: "a", SortOrder: &order, IndentLevel: &indent}, now)
	if !writes || got["sort_order"] != int64(4) || got["indent_level"] != int64(0) || got["updated_at"] != now || len(got) != 3 {
		t.Errorf("reorder = %#v writes=%v", got, writes)
	}
}

func TestSyncPatchAndSyncWriteFollowTheRemindersSyncContract(t *testing.T) {
	t.Parallel()
	now := at("2026-12-10T22:00:00Z")
	yes, no := true, false
	title := "Renamed"
	if patch := rules.SyncPatch(rules.SyncEntry{ID: "a"}, now); len(patch) != 0 {
		t.Errorf("an entry that names no field must produce no patch, got %#v", patch)
	}
	patch := rules.SyncPatch(rules.SyncEntry{ID: "a", Description: &title, Completed: &yes, Exported: &yes, DueAtSet: true}, now)
	for name, want := range map[string]any{
		"description": "Renamed", "completed": true, "status": "completed", "completed_at": now,
		"exported": true, "due_at": nil, "due": nil,
	} {
		if value, present := patch[name]; !present || value != want {
			t.Errorf("patch %s = %#v (present %v), want %#v", name, value, present, want)
		}
	}
	first := at("2026-12-01T08:00:00Z")
	write := rules.SyncWrite(rules.Fields{"completed": true, "completed_at": first, "sync_requested": true}, patch, now)
	if !write.Changed || write.Fields["completed_at"] != first || write.Fields["sync_requested"] != false || write.Fields["updated_at"] != now {
		t.Errorf("sync write = %#v", write.Fields)
	}
	reopen := rules.SyncPatch(rules.SyncEntry{ID: "a", Completed: &no}, now)
	if value, present := reopen["completed_at"]; !present || value != nil || reopen["status"] != "active" {
		t.Errorf("reopen patch = %#v", reopen)
	}
}

func TestMirrorSkipsRecordingDeletedAndUnchangedRows(t *testing.T) {
	t.Parallel()
	for _, field := range []string{"recording", "deleted", "pre_pairing_quarantined", "live"} {
		row := map[string]any{"description": "buy milk", "completed": field == "live"}
		conversation := rules.Fields{field: true, "structured": map[string]any{"action_items": []any{nil, row}}}
		if rules.MirrorCompletion(conversation, "a", "buy milk", true, time.Time{}) != nil || row["completed_at"] != nil {
			t.Errorf("unexpected mirror for %s: %v", field, row)
		}
	}
}
