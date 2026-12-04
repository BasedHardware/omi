package batchobjects

import (
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestAuthorityRejectsForgedAndEarlyEraseAndDoesNotWrite(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	ctx := t.Context()
	owner := batch.Owner{ID: "owner", Epoch: 1}
	authority := Authority{Documents: bench.Store}
	a := queue.AdmittingForTest(t, owner.ID)
	c := batch.EraseScope{Owner: owner, Kind: batch.EraseConversation, ConversationID: "deleted"}
	p := batch.EraseScope{Owner: owner, Kind: batch.EraseProtection, PrivacyGeneration: 1}
	for _, scope := range []batch.EraseScope{c, p} {
		if err := authority.CheckErase(ctx, a, scope); !errors.Is(err, batch.ErrEraseAuthority) {
			t.Fatalf("accepted uncommitted intent: %v", err)
		}
	}
	tombstone := bench.Raw.Doc("users/owner/deleted_conversations/deleted")
	if _, err := tombstone.Set(ctx, map[string]any{"conversation_id": "deleted", "deleted_at": time.Now()}); err != nil {
		t.Fatal(err)
	}
	if err := authority.CheckErase(ctx, a, c); err != nil {
		t.Fatal(err)
	}
	privacy := bench.Raw.Doc("batch_pipeline_privacy/" + hashID(owner.ID))
	const token = "ef7864ae9a2d446297e4aa283a14c493"
	if _, err := privacy.Set(ctx, map[string]any{
		"generation": 1, "blocked": false, "purging": true, "memo_token": token, "memo_schema": 1,
	}); err != nil {
		t.Fatal(err)
	}
	before, err := privacy.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if checkErr := authority.CheckErase(ctx, a, p); checkErr != nil {
		t.Fatal(checkErr)
	}
	if checkErr := authority.CheckErase(ctx, a, c); !errors.Is(checkErr, batch.ErrEraseAuthority) {
		t.Fatalf("accepted stale conversation generation: %v", checkErr)
	}
	after, err := privacy.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if !before.UpdateTime.Equal(after.UpdateTime) || after.Data()["memo_token"] != token || after.Data()["memo_schema"] != int64(1) {
		t.Fatal("authority read mutated the privacy document")
	}
}
