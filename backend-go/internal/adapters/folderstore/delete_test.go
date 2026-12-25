package folderstore_test

import (
	"errors"
	"fmt"
	"sync"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders/rules"
)

func (b bench) members(t *testing.T, folder string) int {
	t.Helper()
	rows, err := b.Raw.Collection("users/"+owner+"/conversations").Where("folder_id", "==", folder).Documents(t.Context()).GetAll()
	if err != nil {
		t.Fatal(err)
	}
	return len(rows)
}

func TestDeleteRehomesMembersIntoTheNamedFolderAndDeletesTheFolder(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "doomed", 0, nil)
	b.folder(t, "target", 1, map[string]any{"conversation_count": int64(5)})
	b.conversation(t, "c1", map[string]any{"folder_id": "doomed", "folder_user_set": true})
	b.conversation(t, "c2", map[string]any{"folder_id": "doomed", "discarded": true})
	b.conversation(t, "c3", map[string]any{"folder_id": "target"})
	b.conversation(t, "other", map[string]any{"folder_id": "elsewhere"})
	if err := b.store.Delete(t.Context(), b.call, "doomed", "target"); err != nil {
		t.Fatal(err)
	}
	if b.Exists(t, "users/"+owner+"/folders/doomed") || b.members(t, "doomed") != 0 || b.members(t, "target") != 3 {
		t.Fatal("the folder is gone and every member is in the target")
	}
	target := b.read(t, folderPath("target"))
	if target["conversation_count"] != int64(2) || target["revision"] != int64(3) {
		t.Fatalf("the target counts its kept members and is stamped once: %v", target)
	}
	c2 := b.read(t, conversationPath("c2"))
	if _, marked := c2["folder_user_set"]; marked || b.read(t, conversationPath("other"))["folder_id"] != "elsewhere" {
		t.Fatal("a re-home is not the user's choice, and other conversations are untouched")
	}
}

func TestDeleteWithNoTargetUsesTheDefaultFolderOrClearsTheFolder(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "first", 0, nil)
	b.folder(t, "second", 1, nil)
	b.conversation(t, "c1", map[string]any{"folder_id": "first"})
	b.conversation(t, "c2", map[string]any{"folder_id": "second"})
	if err := b.store.Delete(t.Context(), b.call, "first", ""); err != nil {
		t.Fatal(err)
	}
	c1 := b.read(t, conversationPath("c1"))
	if value, has := c1["folder_id"]; !has || value != nil {
		t.Fatalf("with no default folder a member's folder becomes null: %v", c1)
	}
	b.folder(t, "legacy-default", 5, map[string]any{"is_default": true})
	if err := b.store.Delete(t.Context(), b.call, "second", ""); err != nil {
		t.Fatal(err)
	}
	if b.read(t, conversationPath("c2"))["folder_id"] != "legacy-default" || b.count(t, "legacy-default") != int64(1) {
		t.Fatal("an old default folder receives the members")
	}
}

func TestDeleteIsRefusedForMissingSystemSelfAndMissingTarget(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "custom", 0, nil)
	b.folder(t, "system", 1, map[string]any{"is_system": true})
	b.conversation(t, "c1", map[string]any{"folder_id": "custom"})
	cases := []struct {
		name, id, moveTo string
		want             error
	}{
		{"a missing folder", "absent", "", folders.ErrFolderNotFound},
		{"a system folder", "system", "custom", folders.ErrSystemFolder},
		{"the folder itself as target", "custom", "custom", folders.ErrDeleteIntoItself},
		{"a missing target", "custom", "ghost", folders.ErrTargetNotFound},
	}
	for _, tc := range cases {
		if err := b.store.Delete(t.Context(), b.call, tc.id, tc.moveTo); !errors.Is(err, tc.want) {
			t.Errorf("%s: want %v, got %v", tc.name, tc.want, err)
		}
	}
	if !b.Exists(t, "users/"+owner+"/folders/custom") || b.members(t, "custom") != 1 {
		t.Fatal("a refused delete changes nothing")
	}
}

func TestDeleteOfMoreThanOnePageLeavesNoMemberBehind(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "doomed", 0, nil)
	b.folder(t, "target", 1, nil)
	total := rules.DeletePage + 7
	for i := range total {
		b.conversation(t, fmt.Sprintf("c%03d", i), map[string]any{"folder_id": "doomed", "discarded": i%2 == 1})
	}
	if err := b.store.Delete(t.Context(), b.call, "doomed", "target"); err != nil {
		t.Fatal(err)
	}
	if b.Exists(t, "users/"+owner+"/folders/doomed") || b.members(t, "doomed") != 0 || b.members(t, "target") != total {
		t.Fatalf("every page must be re-homed before the folder is deleted: %d left", b.members(t, "doomed"))
	}
	kept := int64((total + 1) / 2)
	if b.count(t, "target") != kept {
		t.Fatalf("the target's count is true after the last page: %v, want %d", b.count(t, "target"), kept)
	}
}

func TestDeleteAndMoveIntoTheFolderLeaveNoMemberBehind(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "keep", 0, nil)
	const rounds = 8
	for round := range rounds {
		doomed, id := fmt.Sprintf("doomed-%02d", round), fmt.Sprintf("c%02d", round)
		b.folder(t, doomed, int64(round+1), nil)
		b.conversation(t, id, map[string]any{"folder_id": "keep"})
		start := make(chan struct{})
		var wg sync.WaitGroup
		var moveErr, deleteErr error
		wg.Go(func() { <-start; moveErr = b.store.Move(t.Context(), b.call, id, &doomed) })
		wg.Go(func() { <-start; deleteErr = b.store.Delete(t.Context(), b.call, doomed, "") })
		close(start)
		wg.Wait()
		if deleteErr != nil || (moveErr != nil && !errors.Is(moveErr, folders.ErrFolderNotFound)) {
			t.Fatalf("round %d: move %v, delete %v", round, moveErr, deleteErr)
		}
		if b.Exists(t, "users/"+owner+"/folders/"+doomed) || b.members(t, doomed) != 0 {
			t.Fatalf("round %d: the deleted folder still has a member (move error: %v)", round, moveErr)
		}
		row := b.read(t, conversationPath(id))
		if moveErr != nil && row["folder_id"] != "keep" {
			t.Fatalf("round %d: a refused move must leave the conversation where it was: %v", round, row)
		}
		if moveErr == nil && row["folder_id"] != nil {
			t.Fatalf("round %d: a move that won is re-homed by the delete: %v", round, row)
		}
		// Restore the invariant for the next round's count check.
		keep := "keep"
		if err := b.store.Move(t.Context(), b.call, id, &keep); err != nil {
			t.Fatal(err)
		}
		if b.count(t, "keep") != int64(round+1) {
			t.Fatalf("round %d: the surviving folder's count must match its members: %v", round, b.count(t, "keep"))
		}
	}
}

func TestDeleteFullFinalPageRecountsTargetOnce(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "doomed", 0, nil)
	b.folder(t, "target", 1, nil)
	for i := range rules.DeletePage {
		b.conversation(t, fmt.Sprintf("c%03d", i), map[string]any{"folder_id": "doomed"})
	}
	if err := b.store.Delete(t.Context(), b.call, "doomed", "target"); err != nil {
		t.Fatal(err)
	}
	target := b.read(t, folderPath("target"))
	if target["revision"] != int64(3) || target["conversation_count"] != int64(rules.DeletePage) || b.Exists(t, folderPath("doomed")) {
		t.Fatalf("expected one recount and a completed delete, got target %v", target)
	}
}

func TestDeleteRecountsWithoutDeletedConversations(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "doomed", 0, nil)
	b.folder(t, "target", 1, nil)
	for _, folder := range []string{"doomed", "target"} {
		b.conversation(t, folder+"-unmarked", map[string]any{"folder_id": folder})
		b.conversation(t, folder+"-deleted", map[string]any{"folder_id": folder, "deleted": true})
		b.conversation(t, folder+"-discarded", map[string]any{"folder_id": folder, "discarded": true})
	}
	if err := b.store.Delete(t.Context(), b.call, "doomed", "target"); err != nil {
		t.Fatal(err)
	}
	if got := b.count(t, "target"); got != int64(2) || b.members(t, "target") != 6 {
		t.Fatalf("every row is re-homed and only kept ones are counted: %v", got)
	}
}
