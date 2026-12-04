package batchledger

import (
	"context"
	"errors"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// PublishPhoneStatus applies a monotonic view and permanently redacts invalidated
// rows. A revocation supersedes every ordinary status version.
func (l *Ledger) PublishPhoneStatus(ctx context.Context, g queue.Guarded, write batch.PhoneStatusWrite) error {
	auth := write.Authority
	return l.workTxn(ctx, g, auth.Owner.ID, func(t transaction) error {
		row, ref, err := l.statusRow(t, auth)
		if err != nil || row.Go.PrivacyBlocked || row.Status == "owner_cancelled" {
			return err
		}
		auth := auth
		auth.ConversationIDs = slices.Concat(row.Go.StatusSubjects, auth.ConversationIDs)
		check := l.check(t, auth)
		if errors.Is(check, ErrPrivacy) {
			return redactPhoneStatus(t, ref, row)
		}
		if check != nil {
			return check
		}
		if write.Status.Poll.Access == rules.PollPrivacyBlocked {
			return redactPhoneStatus(t, ref, row)
		}
		if write.Version <= row.Go.StatusVersion {
			return nil
		}
		if write.Status.Poll.Access != rules.PollAllowed || write.Status.Poll.JobID != auth.UploadID {
			return ErrInput
		}
		t.counts.writes++
		return t.tx.Update(ref, phoneFields(write.Version, write.Status, auth.ConversationIDs))
	})
}

func (l *Ledger) statusRow(t transaction, auth batch.Authority) (contentRow, docstore.Ref, error) {
	ref, err := l.contentRef(auth.Owner.ID, auth.ContentID)
	if err != nil {
		return contentRow{}, ref, err
	}
	var row contentRow
	found, err := t.read(ref, &row)
	if err != nil {
		return contentRow{}, ref, err
	}
	if !found || row.Engine != goEngine || row.Epoch != auth.Owner.Epoch ||
		row.Generation != auth.PrivacyGeneration || row.UploadID != auth.UploadID {
		return contentRow{}, ref, ErrConflict
	}
	return row, ref, nil
}

func redactPhoneStatus(t transaction, ref docstore.Ref, row contentRow) error {
	// Keep the original progress shape for the explicit owner cancellation path.
	view := row.Go.Status
	if view == nil {
		view = map[string]any{}
	}
	view["result"] = nil
	view["privacy_blocked"] = true
	t.counts.writes++
	return t.tx.Update(ref, map[string]any{"batch_go.privacy_blocked": true, "batch_go.status": view})
}

func phoneFields(version int64, status batch.PhoneStatus, subjects []string) map[string]any {
	slices.Sort(subjects)
	return map[string]any{
		"batch_go.status": status.LedgerFields(), "batch_go.status_version": version,
		"batch_go.status_subjects": slices.Compact(subjects),
	}
}
