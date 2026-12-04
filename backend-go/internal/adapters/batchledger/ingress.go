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
		bound = row.admission(auth)
		if row.Go.Digest == next.Digest {
			return nil
		}
		if row.Go.Digest != held.Digest {
			return ErrConflict
		}
		bound.Digest = next.Digest
		t.counts.writes++
		return t.tx.Set(ref, newContent(bound))
	})
	return bound, err
}
