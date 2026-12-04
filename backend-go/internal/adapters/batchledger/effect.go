package batchledger

import (
	"context"
	"math"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type partReceipt struct {
	Digest         string  `firestore:"digest"`
	ConversationID string  `firestore:"conversation_id"`
	SpeechSeconds  float64 `firestore:"speech_seconds"`
}

// ApplyPart recovers an exact F3 receipt without writing. Applying a new
// conversation effect is deferred until the projection contract is selected.
func (l *Ledger) ApplyPart(
	ctx context.Context, g queue.Guarded, edit batch.ConversationEdit,
) (batch.EffectReceipt, error) {
	id := edit.ID
	if id.SegmentID == "" || strings.Contains(id.SegmentID, ":") || id.PartID == "" ||
		edit.Digest == "" || edit.ConversationID == "" {
		return batch.EffectReceipt{}, ErrInput
	}
	auth := id.Authority
	if !slices.Contains(auth.ConversationIDs, edit.ConversationID) {
		auth.ConversationIDs = append(slices.Clone(auth.ConversationIDs), edit.ConversationID)
	}
	var receipt partReceipt
	err := l.workTxn(ctx, g, auth.Owner.ID, func(t transaction) error {
		if err := l.check(t, auth); err != nil {
			return err
		}
		row, found, err := l.readContent(t, auth)
		if err != nil {
			return err
		}
		if !found || !row.ownedBy(auth) || row.UploadID != auth.UploadID {
			return ErrConflict
		}
		value, found := row.Go.Parts[id.SegmentID+":"+id.PartID]
		if !found {
			return ErrProjectionDeferred
		}
		if value.Digest != edit.Digest || value.ConversationID != edit.ConversationID ||
			value.SpeechSeconds != edit.SpeechSeconds || value.SpeechSeconds < 0 ||
			math.IsNaN(value.SpeechSeconds) || math.IsInf(value.SpeechSeconds, 0) {
			return ErrConflict
		}
		receipt = value
		return nil
	})
	if err != nil {
		return batch.EffectReceipt{}, err
	}
	return batch.EffectReceipt{
		ID: id, Digest: receipt.Digest, ConversationID: receipt.ConversationID, SpeechSeconds: receipt.SpeechSeconds,
	}, nil
}

// ApplyCompletion is unavailable until the projection and completion contracts are selected.
func (*Ledger) ApplyCompletion(context.Context, queue.Guarded, batch.CompletionEffect) (batch.EffectReceipt, error) {
	return batch.EffectReceipt{}, ErrProjectionDeferred
}

// PublishStatus is unavailable in this kernel cut.
func (*Ledger) PublishStatus(context.Context, queue.Guarded, batch.StatusEffect) (batch.EffectReceipt, error) {
	return batch.EffectReceipt{}, ErrProjectionDeferred
}
