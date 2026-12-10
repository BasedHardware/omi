package rules

import (
	"reflect"
	"slices"
	"testing"
)

func ptr[T any](value T) *T { return &value }

func TestSystemFoldersAreThreeAndNoneIsTheDefault(t *testing.T) {
	t.Parallel()
	folders := SystemFolders()
	if len(folders) != 3 || folders[0].CategoryMapping != "work" || folders[2].Name != "Social" {
		t.Fatalf("unexpected system folders %+v", folders)
	}
	for _, folder := range folders {
		if folder.CategoryMapping == "other" {
			t.Fatal("no system folder maps the catch-all category")
		}
	}
	if SystemFolderSeed("uid-test-1", "work") != "user:uid-test-1:system_folder:work" {
		t.Fatal("the id seed must match Python's document id helper")
	}
	if !NeedsDefaults(0) || NeedsDefaults(1) {
		t.Fatal("defaults are created only when no folder is listed")
	}
}

func TestTheFolderLimitCountsOnlyCustomFolders(t *testing.T) {
	t.Parallel()
	listed := make([]map[string]any, 0, 60)
	for range 49 {
		listed = append(listed, map[string]any{})
	}
	for range 5 {
		listed = append(listed, map[string]any{"is_system": true})
	}
	if AtFolderLimit(listed) {
		t.Fatal("49 custom folders and any number of system folders are under the limit")
	}
	if !AtFolderLimit(append(listed, map[string]any{"is_system": false})) {
		t.Fatal("the 50th custom folder reaches the limit")
	}
}

func TestNextOrderIsOnePastTheHighestIntegerOrder(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name   string
		listed []map[string]any
		want   int64
	}{
		{"the first folder gets order 1", nil, 1},
		{"one past the highest listed order", []map[string]any{{"order": int64(0)}, {"order": int64(7)}}, 8},
		{"a highest order that is not an integer restarts at 1", []map[string]any{{"order": int64(7)}, {"order": "z"}}, 1},
		{"a float order is not an integer", []map[string]any{{"order": 7.0}}, 1},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := NextOrder(tc.listed); got != tc.want {
				t.Fatalf("NextOrder = %d, want %d", got, tc.want)
			}
		})
	}
}

func TestNewFolderTakesCreateDefaultsForAbsentOrEmptyColourAndIcon(t *testing.T) {
	t.Parallel()
	plain := NewFolder(Draft{Name: "Trips", Color: ptr(""), Icon: nil}, "id-1", 4, stamp())
	if plain.Color != DefaultColor || plain.Icon != CreateDefaultIcon || plain.Order != 4 ||
		!plain.CreatedAt.Equal(stamp()) || !plain.UpdatedAt.Equal(stamp()) || plain.IsSystem || plain.ConversationCount != 0 {
		t.Fatalf("unexpected folder %+v", plain)
	}
	styled := NewFolder(Draft{Name: "Trips", Color: ptr("#fff"), Icon: ptr("x"), Description: ptr("d")}, "id-1", 1, stamp())
	if styled.Color != "#fff" || styled.Icon != "x" || *styled.Description != "d" {
		t.Fatalf("unexpected folder %+v", styled)
	}
}

func TestPatchFieldsWriteOnlyWhatWasSent(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name  string
		patch Patch
		want  map[string]any
	}{
		{"an empty patch writes nothing", Patch{}, map[string]any{}},
		{"a sent null description clears it", Patch{DescriptionSent: true}, map[string]any{"description": nil}},
		{"sent values are written", Patch{Name: ptr("n"), Color: ptr("c"), Icon: ptr("i"), Order: ptr(int64(0)),
			Description: ptr("d"), DescriptionSent: true},
			map[string]any{"name": "n", "color": "c", "icon": "i", "order": int64(0), "description": "d"}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := PatchFields(tc.patch); !reflect.DeepEqual(got, tc.want) {
				t.Fatalf("PatchFields = %v, want %v", got, tc.want)
			}
		})
	}
}

func TestRevisionOfAnOldDocumentNeverReusesOne(t *testing.T) {
	t.Parallel()
	old, stamped := map[string]any{}, map[string]any{"revision": int64(4)}
	if UpdateStep(old) != StepBlind || UpdateStep(stamped) != StepAfterStoredRevision {
		t.Fatal("an update adds two to an unstamped document and one to a stamped one")
	}
	if NextRevision(old, UpdateStep(old)) != int64(2) || NextRevision(stamped, UpdateStep(stamped)) != int64(5) {
		t.Fatal("unexpected update revisions")
	}
	if NextRevision(stamped, StepBlind) != int64(6) || NextRevision(map[string]any{"revision": 1.0}, StepBlind) != 3.0 ||
		NextRevision(map[string]any{"revision": "x"}, StepBlind) != int64(2) {
		t.Fatal("a blind write adds two; a non-numeric revision is replaced by the step")
	}
}

func TestDeleteIsRefusedInAFixedOrder(t *testing.T) {
	t.Parallel()
	custom, system := map[string]any{"is_system": false}, map[string]any{"is_system": true}
	cases := []struct {
		name  string
		facts DeleteFacts
		want  DeleteRefusal
	}{
		{"a missing folder is not found", DeleteFacts{FolderID: "a"}, DeleteFolderMissing},
		{"a system folder cannot be deleted, whatever the target", DeleteFacts{FolderID: "a", Exists: true, Fields: system, MoveTo: "a"}, DeleteSystemFolder},
		{"a folder cannot be emptied into itself", DeleteFacts{FolderID: "a", Exists: true, Fields: custom, MoveTo: "a", TargetExists: true}, DeleteIntoItself},
		{"a named target must exist", DeleteFacts{FolderID: "a", Exists: true, Fields: custom, MoveTo: "b"}, DeleteTargetMissing},
		{"a custom folder with an existing target is deleted", DeleteFacts{FolderID: "a", Exists: true, Fields: custom, MoveTo: "b", TargetExists: true}, DeleteAllowed},
		{"a custom folder with no target is deleted", DeleteFacts{FolderID: "a", Exists: true, Fields: custom}, DeleteAllowed},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := DecideDelete(tc.facts); got != tc.want {
				t.Fatalf("DecideDelete = %d, want %d", got, tc.want)
			}
		})
	}
}

func TestRehomeTargetIsTheNamedFolderThenTheFirstOtherDefaultThenNowhere(t *testing.T) {
	t.Parallel()
	listed := []Listed{{ID: "a", Fields: map[string]any{"is_default": true}}, {ID: "b", Fields: map[string]any{}},
		{ID: "c", Fields: map[string]any{"is_default": true}}}
	if RehomeTarget("a", "b", listed) != "b" {
		t.Fatal("a named target wins")
	}
	if RehomeTarget("a", "", listed) != "c" {
		t.Fatal("the folder being deleted is never its own default target")
	}
	if RehomeTarget("x", "", listed[1:2]) != "" {
		t.Fatal("with no default folder the conversations go nowhere")
	}
}

func TestUnknownIDsKeepRequestOrder(t *testing.T) {
	t.Parallel()
	listed := []Listed{{ID: "a"}, {ID: "b"}}
	if got := UnknownIDs([]string{"z", "a", "y"}, listed); !slices.Equal(got, []string{"z", "y"}) {
		t.Fatalf("UnknownIDs = %v", got)
	}
	if UnknownIDs([]string{"b", "a"}, listed) != nil {
		t.Fatal("all known ids leave nothing unknown")
	}
}
