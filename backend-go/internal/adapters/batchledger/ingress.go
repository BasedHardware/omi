package batchledger

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

var _ batch.IngressLedger = (*Ledger)(nil)
var _ batch.IngressFunding = (*Ledger)(nil)

// ObserveIngress reads the pin, privacy and existing content before audio work.
func (l *Ledger) ObserveIngress(ctx context.Context, a queue.Admitting, auth batch.Authority) (batch.AdmissionReceipt, bool, error) {
	var receipt batch.AdmissionReceipt
	err := l.admissionTxn(ctx, a, auth.Owner.ID, func(t transaction) error {
		receipt = batch.AdmissionReceipt{}
		if err := l.check(t, auth); err != nil {
			return err
		}
		row, found, err := l.readContent(t, auth)
		if err != nil || !found {
			return err
		}
		if !row.ownedBy(auth) {
			return ErrConflict
		}
		receipt = row.admission(auth)
		return nil
	})
	return receipt, receipt.Digest != "", err
}

// FundIngress observes the non-ledger admission facts for an authorized drain.
func (l *Ledger) FundIngress(ctx context.Context, a queue.Admitting, auth batch.Authority) (rules.AdmissionInput, error) {
	if l.config.AdmissionPolicy == nil {
		return rules.AdmissionInput{}, ErrAdmissionPolicy
	}
	return l.config.AdmissionPolicy.Funding(ctx, a, auth)
}

// ConvertAdmission replaces one proven original held receipt with its admitted
// sibling set, retaining the original public handle and first acceptance.
func (l *Ledger) ConvertAdmission(ctx context.Context, a queue.Admitting, held, next batch.AdmissionReceipt) (batch.AdmissionReceipt, error) {
	auth := next.Authority
	if held.Authority.Owner != auth.Owner || held.Authority.ContentID != auth.ContentID || held.Authority.UploadID != auth.UploadID ||
		held.Authority.PrivacyGeneration != auth.PrivacyGeneration || held.Digest == "" || next.Digest == "" {
		return batch.AdmissionReceipt{}, ErrInput
	}
	ref, err := l.contentRef(auth.Owner.ID, auth.ContentID)
	if err != nil {
		return batch.AdmissionReceipt{}, err
	}
	var bound batch.AdmissionReceipt
	err = l.admissionTxn(ctx, a, auth.Owner.ID, func(t transaction) error {
		if checkErr := l.check(t, auth); checkErr != nil {
			return checkErr
		}
		row, found, readErr := l.readContent(t, auth)
		if readErr != nil {
			return readErr
		}
		if !found || !row.ownedBy(auth) || row.UploadID != auth.UploadID {
			return ErrConflict
		}
		bound = row.admission(auth)
		if row.Go.Digest == next.Digest {
			return nil
		}
		if row.Go.Digest != held.Digest {
			return ErrConflict
		}
		bound.Digest = next.Digest
		t.counts.writes++
		return t.tx.Update(ref, map[string]any{"batch_go.admission_digest": bound.Digest})
	})
	return bound, err
}

// CheckSourceCanonical verifies live privacy and the completed canonical ledger.
func (l *Ledger) CheckSourceCanonical(ctx context.Context, a queue.Admitting, auth batch.Authority) error {
	return l.admissionTxn(ctx, a, auth.Owner.ID, func(t transaction) error {
		return l.checkSourceCanonical(t, auth)
	})
}

func (l *Ledger) checkSourceCanonical(t transaction, auth batch.Authority) error {
	if err := l.check(t, auth); err != nil {
		return err
	}
	row, found, err := l.readContent(t, auth)
	if err != nil {
		return err
	}
	if !found || !row.ownedBy(auth) || row.UploadID != auth.UploadID || row.Status != "completed" {
		return batch.ErrSourceAliasChanged
	}
	return nil
}

// ForwardCoalescedAdmission points the original content at a proven Go target.
// Polling keeps the original handle and reads the target by exact content ID.
func (l *Ledger) ForwardCoalescedAdmission(ctx context.Context, a queue.Admitting, held, target batch.AdmissionReceipt) error {
	from, to := held.Authority, target.Authority
	if from.Owner != to.Owner || from.PrivacyGeneration != to.PrivacyGeneration || from.ContentID == to.ContentID {
		return ErrInput
	}
	ref, err := l.contentRef(from.Owner.ID, from.ContentID)
	if err != nil {
		return err
	}
	return l.admissionTxn(ctx, a, from.Owner.ID, func(t transaction) error {
		for _, receipt := range []batch.AdmissionReceipt{held, target} {
			if checkErr := l.checkForwardingReceipt(t, receipt); checkErr != nil {
				return checkErr
			}
		}
		var forwarding struct {
			Go struct {
				CoalescedContent string `firestore:"coalesced_content_id"`
			} `firestore:"batch_go"`
		}
		if _, err := t.read(ref, &forwarding); err != nil {
			return err
		}
		switch forwarding.Go.CoalescedContent {
		case to.ContentID:
			return nil
		case "":
		default:
			return ErrConflict
		}
		t.counts.writes++
		return t.tx.Update(ref, map[string]any{"batch_go.coalesced_content_id": to.ContentID})
	})
}

func (l *Ledger) checkForwardingReceipt(t transaction, receipt batch.AdmissionReceipt) error {
	auth := receipt.Authority
	if err := l.check(t, auth); err != nil {
		return err
	}
	row, found, err := l.readContent(t, auth)
	if err != nil {
		return err
	}
	if !found || !row.ownedBy(auth) || row.UploadID != auth.UploadID || row.Go.Digest != receipt.Digest {
		return ErrConflict
	}
	return nil
}
