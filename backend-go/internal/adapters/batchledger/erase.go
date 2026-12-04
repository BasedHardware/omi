package batchledger

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// CheckErase confirms that Firestore has already installed the matching fence.
// Owner cancellation requires the content ID to address its canonical ledger.
func (l *Ledger) CheckErase(ctx context.Context, a queue.Admitting, scope batch.EraseScope) error {
	uid := scope.Owner.ID
	if err := checkOwner(a, uid); err != nil {
		return err
	}
	switch scope.Kind {
	case "account":
		return l.checkAccountErase(ctx, a, uid)
	case "conversation", "protection":
		return l.admissionTxn(ctx, a, uid, func(t transaction) error {
			return checkScopedErase(t, scope)
		})
	case "owner_cancel":
		return l.checkOwnerCancel(ctx, a, scope)
	default:
		return ErrEraseUnverified
	}
}

func (l *Ledger) checkAccountErase(ctx context.Context, a queue.Admitting, uid string) error {
	fields, err := l.docs.ReadDeletionMarker(ctx, uid)
	if l.meter != nil {
		for _, m := range (operationCounts{privacyReads: 1}).measurements() {
			l.meter.ObserveAdmission(a, m)
		}
	}
	if err != nil {
		return err
	}
	if status, valid := fields["wipe_status"].(string); !valid || status != "running" {
		return ErrEraseUnverified
	}
	return a.Err()
}

func checkScopedErase(t transaction, scope batch.EraseScope) error {
	if scope.Kind == "conversation" {
		found, err := t.tombstoned(scope.Owner.ID, scope.ConversationID)
		if err != nil {
			return err
		}
		if !found {
			return ErrEraseUnverified
		}
		return nil
	}
	row, err := t.privacy(scope.Owner.ID)
	if err != nil {
		return err
	}
	if scope.PrivacyGeneration <= 0 || row.generation != scope.PrivacyGeneration ||
		(!row.blocked && !row.purging) {
		return ErrEraseUnverified
	}
	return nil
}

func (l *Ledger) checkOwnerCancel(ctx context.Context, a queue.Admitting, scope batch.EraseScope) error {
	if l.config.CancelContent == nil || scope.Owner.Epoch <= 0 || scope.UploadID == "" || scope.PrivacyGeneration < 0 {
		return ErrEraseUnverified
	}
	contentID, err := l.config.CancelContent.ContentForUpload(ctx, a, scope)
	if err != nil {
		return err
	}
	ref, err := l.contentRef(scope.Owner.ID, contentID)
	if err != nil {
		return err
	}
	return l.admissionTxn(ctx, a, scope.Owner.ID, func(t transaction) error {
		var row contentRow
		found, err := t.read(ref, &row)
		if err != nil {
			return err
		}
		if !found || row.Engine != goEngine || row.Epoch != scope.Owner.Epoch ||
			row.UploadID != scope.UploadID || row.Generation != scope.PrivacyGeneration ||
			row.Status != "owner_cancelled" {
			return ErrEraseUnverified
		}
		return nil
	})
}
