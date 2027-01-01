package folderstore_test

import (
	"errors"
	"fmt"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
)

// early seeds a folder with one ordinary recording and one for each way a row carries the pre-pairing mark.
func early(t *testing.T) bench {
	t.Helper()
	b := open(t)
	b.folder(t, "a", 0, map[string]any{"conversation_count": int64(9)})
	b.folder(t, "b", 1, nil)
	b.conversation(t, "c", map[string]any{"folder_id": "a"})
	b.conversation(t, "both", map[string]any{"folder_id": "a", "pre_pairing_quarantined": true, "home_hidden_reason": "pre_account_untrusted_capture"})
	b.conversation(t, "flag", map[string]any{"folder_id": "a", "pre_pairing_quarantined": true})
	b.conversation(t, "reason", map[string]any{"folder_id": "a", "home_hidden_reason": "pre_account_untrusted_capture"})
	return b
}

func TestAnEarlyRecordingIsNotMoved(t *testing.T) {
	t.Parallel()
	b := early(t)
	target := "b"
	var missing *folders.ConversationNotFoundError
	for _, id := range []string{"both", "flag", "reason"} {
		before := b.read(t, conversationPath(id))
		if err := b.store.Move(t.Context(), b.call, id, &target); !errors.As(err, &missing) || missing.Bulk || missing.ID != id {
			t.Errorf("%s: %v", id, err)
		}
		if _, err := b.store.BulkMove(t.Context(), b.call, target, []string{"c", id}); !errors.As(err, &missing) || !missing.Bulk || missing.ID != id {
			t.Errorf("%s in bulk: %v", id, err)
		}
		if after := b.read(t, conversationPath(id)); fmt.Sprint(before) != fmt.Sprint(after) {
			t.Errorf("%s changed: %v", id, after)
		}
	}
	if b.read(t, conversationPath("c"))["folder_id"] != "a" {
		t.Fatal("a refused bulk move moves nothing")
	}
}

func TestAFolderCountLeavesEarlyRecordingsOut(t *testing.T) {
	t.Parallel()
	b := early(t)
	b.conversation(t, "d", map[string]any{"folder_id": "a"})
	target := "b"
	if err := b.store.Move(t.Context(), b.call, "d", &target); err != nil {
		t.Fatal(err)
	}
	if b.count(t, "a") != int64(1) || b.count(t, "b") != int64(1) {
		t.Fatalf("a=%v b=%v", b.count(t, "a"), b.count(t, "b"))
	}
	if err := b.store.Delete(t.Context(), b.call, "a", "b"); err != nil {
		t.Fatal(err)
	}
	if b.members(t, "a") != 0 || b.members(t, "b") != 5 || b.count(t, "b") != int64(2) {
		t.Fatalf("every row follows its folder and only the ordinary ones count: %v", b.count(t, "b"))
	}
}
