package batchobjects

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Authority reads the committed Python privacy and conversation intents.
// Account wipes and upload cancellations have separate grant issuers.
type Authority struct {
	Documents *docstore.Store
}

var _ batch.EraseAuthority = Authority{}

// CheckErase requires a live tenant scope and a matching committed fence.
func (s Authority) CheckErase(ctx context.Context, a queue.Admitting, scope batch.EraseScope) error {
	if a.Tenant() != scope.Owner.ID || batch.ValidateEraseScope(scope) != nil ||
		(scope.Kind != batch.EraseConversation && scope.Kind != batch.EraseProtection) {
		return batch.ErrEraseAuthority
	}
	return s.Documents.Fenced(ctx, a, scope.Owner.ID, func(tx *docstore.Tx) error {
		return readIntent(tx, scope)
	})
}

func readIntent(tx *docstore.Tx, scope batch.EraseScope) error {
	ref, err := docstore.Doc("batch_pipeline_privacy", hashID(scope.Owner.ID))
	if err != nil {
		return err
	}
	var privacy map[string]any
	found, err := tx.Get(ref, &privacy)
	if err != nil {
		return err
	}
	generation, valid := privacy["generation"].(int64)
	if (!found && scope.PrivacyGeneration != 0) || (found && (!valid || generation != scope.PrivacyGeneration)) {
		return batch.ErrEraseAuthority
	}
	if scope.Kind == batch.EraseProtection {
		if found && privacy["purging"] == true && privacy["blocked"] == false {
			return nil
		}
		return batch.ErrEraseAuthority
	}
	return checkTombstone(tx, scope)
}

func checkTombstone(tx *docstore.Tx, scope batch.EraseScope) error {
	ref, err := docstore.Doc("users", scope.Owner.ID, "deleted_conversations", scope.ConversationID)
	if err != nil {
		return err
	}
	var row map[string]any
	found, err := tx.Get(ref, &row)
	if err != nil {
		return err
	}
	stamp, valid := row["deleted_at"].(time.Time)
	if !found || row["conversation_id"] != scope.ConversationID || !valid || stamp.IsZero() {
		return batch.ErrEraseAuthority
	}
	return nil
}
