package folderstore_test

import (
	"context"
	"errors"
	"fmt"
	"sync"
	"testing"

	"cloud.google.com/go/firestore"

	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders/rules"
)

func (b bench) count(t *testing.T, folder string) any {
	t.Helper()
	return b.read(t, b.folders().Doc(folder))["conversation_count"]
}

func TestMoveFilesTheConversationMarksTheChoiceAndRecountsBothFolders(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "a", 0, map[string]any{"conversation_count": int64(9)})
	b.folder(t, "b", 1, map[string]any{"revision": int64(3)})
	b.conversation(t, "c1", map[string]any{"folder_id": "a", "status": "completed"})
	b.conversation(t, "c2", map[string]any{"folder_id": "a"})
	b.conversation(t, "c3", map[string]any{"folder_id": "a", "discarded": true})
	target := "b"
	if err := b.store.Move(t.Context(), b.call, "c1", &target); err != nil {
		t.Fatal(err)
	}
	moved := b.read(t, b.conversations().Doc("c1"))
	if moved["folder_id"] != "b" || moved["folder_user_set"] != true || moved["status"] != "completed" {
		t.Fatalf("only the folder fields change: %v", moved)
	}
	a, bb := b.read(t, b.folders().Doc("a")), b.read(t, b.folders().Doc("b"))
	if a["conversation_count"] != int64(1) || bb["conversation_count"] != int64(1) {
		t.Fatalf("counts are recounted, so a stale stored count heals: a=%v b=%v", a["conversation_count"], bb["conversation_count"])
	}
	if a["revision"] != int64(3) || bb["revision"] != int64(5) {
		t.Fatalf("each recount is one blind revision step: a=%v b=%v", a["revision"], bb["revision"])
	}
	if err := b.store.Move(t.Context(), b.call, "c3", &target); err != nil {
		t.Fatal(err)
	}
	if b.count(t, "a") != int64(1) || b.count(t, "b") != int64(1) || b.read(t, b.folders().Doc("b"))["revision"] != int64(7) {
		t.Fatal("a discarded conversation moves without changing a count, and both folders are still stamped")
	}
}

func TestMoveOutOfEveryFolderStoresWhatWasSent(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "a", 0, nil)
	b.conversation(t, "c1", map[string]any{"folder_id": "a"})
	b.conversation(t, "c2", map[string]any{"folder_id": "a"})
	if err := b.store.Move(t.Context(), b.call, "c1", nil); err != nil {
		t.Fatal(err)
	}
	empty := ""
	if err := b.store.Move(t.Context(), b.call, "c2", &empty); err != nil {
		t.Fatal(err)
	}
	c1, c2 := b.read(t, b.conversations().Doc("c1")), b.read(t, b.conversations().Doc("c2"))
	if value, has := c1["folder_id"]; !has || value != nil || c1["folder_user_set"] != true {
		t.Fatalf("a null target is stored as null: %v", c1)
	}
	if c2["folder_id"] != "" || b.count(t, "a") != int64(0) {
		t.Fatalf("an empty target is stored as sent and the folder left is recounted: %v", c2)
	}
}

func TestMoveWithinOneFolderStampsItTwiceAndKeepsItsCount(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "a", 0, nil)
	b.conversation(t, "c1", map[string]any{"folder_id": "a"})
	target := "a"
	if err := b.store.Move(t.Context(), b.call, "c1", &target); err != nil {
		t.Fatal(err)
	}
	a := b.read(t, b.folders().Doc("a"))
	if a["conversation_count"] != int64(1) || a["revision"] != int64(5) {
		t.Fatalf("want count 1 and two revision steps, got %v", a)
	}
}

func TestMoveRefusesMissingDeletedRecordingAndLockedConversationsAndMissingFolders(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "a", 0, nil)
	b.conversation(t, "deleted", map[string]any{"deleted": true})
	b.conversation(t, "recording", map[string]any{"recording": map[string]any{"state": "live"}})
	b.conversation(t, "locked", map[string]any{"is_locked": true})
	b.conversation(t, "fine", map[string]any{"folder_id": "gone"})
	target, ghost := "a", "ghost"
	var missing *folders.ConversationNotFoundError
	for _, id := range []string{"absent", "deleted", "recording"} {
		if err := b.store.Move(t.Context(), b.call, id, &target); !errors.As(err, &missing) || missing.Bulk {
			t.Errorf("%s: want conversation not found, got %v", id, err)
		}
	}
	if err := b.store.Move(t.Context(), b.call, "locked", &target); !errors.Is(err, folders.ErrConversationLocked) {
		t.Fatalf("want locked, got %v", err)
	}
	if err := b.store.Move(t.Context(), b.call, "locked", &ghost); !errors.Is(err, folders.ErrConversationLocked) {
		t.Fatalf("the conversation is checked before the folder: %v", err)
	}
	if err := b.store.Move(t.Context(), b.call, "fine", &ghost); !errors.Is(err, folders.ErrFolderNotFound) {
		t.Fatalf("want folder not found, got %v", err)
	}
	fine := b.read(t, b.conversations().Doc("fine"))
	if _, set := fine["folder_user_set"]; set || fine["folder_id"] != "gone" || b.count(t, "a") != int64(0) {
		t.Fatalf("a refused move writes nothing: %v", fine)
	}
	if err := b.store.Move(t.Context(), b.call, "fine", &target); err != nil {
		t.Fatalf("a conversation pointing at a folder deleted long ago can still be moved: %v", err)
	}
}

// finalize plays the finalization writer: in its own transaction it reads the conversation,
// and unless the user has chosen a folder it assigns one and counts it, and it always
// writes its own fields. It is the conflicting writer the move must neither lose nor undo.
func (b bench) finalize(ctx context.Context, id, folder string) error {
	conversation, assigned := b.conversations().Doc(id), b.folders().Doc(folder)
	return b.Raw.RunTransaction(ctx, func(_ context.Context, tx *firestore.Transaction) error {
		snapshot, err := tx.Get(conversation)
		if err != nil {
			return err
		}
		row := snapshot.Data()
		updates := []firestore.Update{{Path: "status", Value: "completed"}, {Path: "structured.title", Value: "Generated"}}
		if row["folder_user_set"] != true && row["folder_id"] == nil {
			count, err := tx.Get(assigned)
			if err != nil {
				return err
			}
			updates = append(updates, firestore.Update{Path: "folder_id", Value: folder})
			next := count.Data()["conversation_count"].(int64) + 1
			if err := tx.Update(assigned, []firestore.Update{{Path: "conversation_count", Value: next}}); err != nil {
				return err
			}
		}
		return tx.Update(conversation, updates)
	})
}

func TestMoveAndFinalizationWriteNeitherLosesTheOther(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "chosen", 0, nil)
	b.folder(t, "assigned", 1, nil)
	const rounds = 12
	target := "chosen"
	for round := range rounds {
		id := fmt.Sprintf("c%02d", round)
		b.conversation(t, id, map[string]any{"folder_id": nil, "status": "processing"})
		start := make(chan struct{})
		var wg sync.WaitGroup
		var moveErr, finalizeErr error
		wg.Go(func() { <-start; moveErr = b.store.Move(t.Context(), b.call, id, &target) })
		wg.Go(func() { <-start; finalizeErr = b.finalize(t.Context(), id, "assigned") })
		close(start)
		wg.Wait()
		if err := errors.Join(moveErr, finalizeErr); err != nil {
			t.Fatalf("round %d: %v", round, err)
		}
		row := b.read(t, b.conversations().Doc(id))
		if row["folder_id"] != "chosen" || row["folder_user_set"] != true {
			t.Fatalf("round %d: the user's folder must win: %v", round, row)
		}
		if row["status"] != "completed" || row["structured"].(map[string]any)["title"] != "Generated" {
			t.Fatalf("round %d: finalization's fields must survive the move: %v", round, row)
		}
		if b.count(t, "chosen") != int64(round+1) || b.count(t, "assigned") != int64(0) {
			t.Fatalf("round %d: counts must match membership: chosen=%v assigned=%v", round, b.count(t, "chosen"), b.count(t, "assigned"))
		}
	}
}

func TestBulkMoveMovesEveryConversationOrNone(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "a", 0, nil)
	b.folder(t, "b", 1, nil)
	b.folder(t, "t", 2, nil)
	b.conversation(t, "c1", map[string]any{"folder_id": "a"})
	b.conversation(t, "c2", map[string]any{"folder_id": "b", "discarded": true})
	b.conversation(t, "c3", map[string]any{"folder_id": nil})
	b.conversation(t, "locked", map[string]any{"folder_id": "a", "is_locked": true})
	var missing *folders.ConversationNotFoundError
	_, err := b.store.BulkMove(t.Context(), b.call, "t", []string{"c1", "absent", "locked"})
	if !errors.As(err, &missing) || missing.ID != "absent" || !missing.Bulk {
		t.Fatalf("the first refused conversation, in request order, names the refusal: %v", err)
	}
	if _, err := b.store.BulkMove(t.Context(), b.call, "t", []string{"c1", "locked"}); !errors.Is(err, folders.ErrConversationLocked) {
		t.Fatalf("want locked, got %v", err)
	}
	if b.read(t, b.conversations().Doc("c1"))["folder_id"] != "a" || b.read(t, b.folders().Doc("t"))["revision"] != int64(1) {
		t.Fatal("a refused bulk move moves nothing")
	}
	if _, err := b.store.BulkMove(t.Context(), b.call, "ghost", nil); !errors.Is(err, folders.ErrFolderNotFound) {
		t.Fatalf("want folder not found, got %v", err)
	}
	moved, err := b.store.BulkMove(t.Context(), b.call, "t", []string{"c1", "c2", "c3", "c1"})
	if err != nil || moved != 4 {
		t.Fatalf("the result counts the ids as sent: %d, %v", moved, err)
	}
	for _, id := range []string{"c1", "c2", "c3"} {
		if row := b.read(t, b.conversations().Doc(id)); row["folder_id"] != "t" || row["folder_user_set"] != true {
			t.Fatalf("%s was not moved: %v", id, row)
		}
	}
	// The locked conversation stays in a and is still counted there.
	if b.count(t, "a") != int64(1) || b.count(t, "b") != int64(0) || b.count(t, "t") != int64(2) {
		t.Fatalf("counts: a=%v b=%v t=%v", b.count(t, "a"), b.count(t, "b"), b.count(t, "t"))
	}
	for _, folder := range []string{"a", "b", "t"} {
		if b.read(t, b.folders().Doc(folder))["revision"] != int64(3) {
			t.Fatalf("%s must be stamped exactly once", folder)
		}
	}
	if moved, err := b.store.BulkMove(t.Context(), b.call, "t", nil); err != nil || moved != 0 || b.read(t, b.folders().Doc("t"))["revision"] != int64(3) {
		t.Fatalf("an empty bulk move writes nothing: %d, %v", moved, err)
	}
}

func TestBulkMoveOfTheLargestRequestIsOneTransaction(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "t", 0, nil)
	ids := make([]string, 0, rules.MaxBulkMove)
	for i := range rules.MaxBulkMove {
		id := fmt.Sprintf("c%03d", i)
		ids = append(ids, id)
		b.folder(t, "from-"+id, int64(i+1), nil)
		b.conversation(t, id, map[string]any{"folder_id": "from-" + id})
	}
	moved, err := b.store.BulkMove(t.Context(), b.call, "t", ids)
	if err != nil || moved != rules.MaxBulkMove || b.count(t, "t") != int64(rules.MaxBulkMove) || b.count(t, "from-c199") != int64(0) {
		t.Fatalf("the largest request, each from its own folder, fits one commit: %d, %v", moved, err)
	}
}
