package rules

import (
	"slices"
	"testing"
)

func TestAConversationIsMovableOnlyWhenItExistsIsFinishedAndIsNotLocked(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name   string
		exists bool
		fields map[string]any
		want   MoveRefusal
	}{
		{"a missing conversation is not found", false, nil, MoveConversationMissing},
		{"a recording is not found", true, map[string]any{"recording": true}, MoveConversationMissing},
		{"a deleted conversation is not found, even when locked", true, map[string]any{"deleted": true, "is_locked": true}, MoveConversationMissing},
		{"a locked conversation needs a paid plan", true, map[string]any{"is_locked": true}, MoveConversationLocked},
		{"false and absent flags allow the move", true, map[string]any{"deleted": false, "recording": nil}, MoveAllowed},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := DecideConversation(tc.exists, tc.fields); got != tc.want {
				t.Fatalf("DecideConversation = %d, want %d", got, tc.want)
			}
		})
	}
}

func TestAConversationIsCountedOnlyWhenDiscardedIsExactlyFalseAndNotDeleted(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name   string
		fields map[string]any
		want   Member
	}{
		{"kept and filed", map[string]any{"folder_id": "a", "discarded": false}, Member{Folder: "a", Counted: true}},
		{"discarded", map[string]any{"folder_id": "a", "discarded": true}, Member{Folder: "a"}},
		{"deleted", map[string]any{"folder_id": "a", "discarded": false, "deleted": true}, Member{Folder: "a"}},
		{"deleted stored as false", map[string]any{"folder_id": "a", "discarded": false, "deleted": false}, Member{Folder: "a", Counted: true}},
		{"an old document without the discarded field is not counted", map[string]any{"folder_id": "a"}, Member{Folder: "a"}},
		{"a null folder is no folder", map[string]any{"folder_id": nil, "discarded": false}, Member{Counted: true}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := MemberOf(tc.fields); got != tc.want {
				t.Fatalf("MemberOf = %+v, want %+v", got, tc.want)
			}
		})
	}
}

func TestASingleMoveRecountsTheFolderLeftAndTheFolderEntered(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name   string
		member Member
		target string
		want   []Recount
	}{
		{"a counted conversation leaves one folder and enters another", Member{Folder: "a", Counted: true}, "b",
			[]Recount{{Folder: "a", Delta: -1, Stamps: 1}, {Folder: "b", Delta: 1, Stamps: 1}}},
		{"a discarded conversation changes no count but both folders are still recounted", Member{Folder: "a"}, "b",
			[]Recount{{Folder: "a", Stamps: 1}, {Folder: "b", Stamps: 1}}},
		{"a move within one folder recounts it twice and changes nothing", Member{Folder: "a", Counted: true}, "a",
			[]Recount{{Folder: "a", Stamps: 2}}},
		{"a move out of every folder recounts only the folder left", Member{Folder: "a", Counted: true}, "",
			[]Recount{{Folder: "a", Delta: -1, Stamps: 1}}},
		{"an unfiled conversation moved nowhere recounts nothing", Member{Counted: true}, "", nil},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := SingleMove(tc.member, tc.target); !slices.Equal(got, tc.want) {
				t.Fatalf("SingleMove = %+v, want %+v", got, tc.want)
			}
		})
	}
}

func TestABulkMoveRecountsEveryAffectedFolderOnce(t *testing.T) {
	t.Parallel()
	members := []Member{{Folder: "a", Counted: true}, {Folder: "a"}, {Folder: "b", Counted: true}, {Counted: true},
		{Folder: "t", Counted: true}}
	want := []Recount{{Folder: "a", Delta: -1, Stamps: 1}, {Folder: "b", Delta: -1, Stamps: 1}, {Folder: "t", Delta: 3, Stamps: 1}}
	if got := BulkMove(members, "t"); !slices.Equal(got, want) {
		t.Fatalf("BulkMove = %+v, want %+v", got, want)
	}
	if got := BulkMove([]Member{{Folder: "a"}}, "t"); !slices.Equal(got, []Recount{{Folder: "a", Stamps: 1}, {Folder: "t", Stamps: 1}}) {
		t.Fatalf("the target is recounted even when no count changes: %+v", got)
	}
	if Rehome(members) != 4 || MaxBulkMove*2+1 >= 500 || DeletePage+2 >= 500 {
		t.Fatal("a delete page moves its counted members, and both bounds stay under 500 writes")
	}
}
