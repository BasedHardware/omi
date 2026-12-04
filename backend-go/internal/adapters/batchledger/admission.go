package batchledger

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const ledgerRetentionDays = 45

type contentRow struct {
	Engine       string    `firestore:"engine"`
	Epoch        int64     `firestore:"engine_epoch"`
	Generation   int64     `firestore:"privacy_generation"`
	UploadID     string    `firestore:"job_id"`
	UsageSeconds float64   `firestore:"usage_committed_seconds,omitempty"`
	UsageAt      time.Time `firestore:"usage_committed_at,omitempty"`
	Status       string    `firestore:"status"`
	Go           goContent `firestore:"batch_go"`
}

type goContent struct {
	LegacyEffects    map[string]string      `firestore:"legacy_effects,omitempty"`
	Digest           string                 `firestore:"admission_digest"`
	Accepted         time.Time              `firestore:"accepted_at"`
	Intents          map[string][]byte      `firestore:"completion_intents,omitempty"`
	CompletedVersion int64                  `firestore:"completed_version,omitempty"`
	StatusVersion    int64                  `firestore:"status_version,omitempty"`
	PrivacyBlocked   bool                   `firestore:"privacy_blocked,omitempty"`
	Status           map[string]any         `firestore:"status,omitempty"`
	StatusSubjects   []string               `firestore:"status_subjects,omitempty"`
	Parts            map[string]partReceipt `firestore:"parts,omitempty"`
}

func (r contentRow) ownedBy(authority batch.Authority) bool {
	return r.Engine == goEngine && r.Epoch == authority.Owner.Epoch &&
		r.Generation == authority.PrivacyGeneration && r.Status != "owner_cancelled" &&
		r.UploadID != "" && r.Go.Digest != "" && !r.Go.Accepted.IsZero()
}

func (r contentRow) admission(authority batch.Authority) batch.AdmissionReceipt {
	authority.UploadID = r.UploadID
	return batch.AdmissionReceipt{Authority: authority, Digest: r.Go.Digest, Accepted: r.Go.Accepted}
}

func (l *Ledger) readContent(t transaction, authority batch.Authority) (contentRow, bool, error) {
	var row contentRow
	ref, err := l.contentRef(authority.Owner.ID, authority.ContentID)
	if err != nil {
		return row, false, err
	}
	found, err := t.read(ref, &row)
	return row, found, err
}

// ObserveAdmission supplies the ledger's existing-claim fact. Staged input and
// authoritative funding facts come from the admission caller's other sources.
func (l *Ledger) ObserveAdmission(
	ctx context.Context, a queue.Admitting, authority batch.Authority,
) (rules.AdmissionInput, error) {
	var observation rules.AdmissionInput
	err := l.admissionTxn(ctx, a, authority.Owner.ID, func(t transaction) error {
		observation = rules.AdmissionInput{}
		if err := l.check(t, authority); err != nil {
			return err
		}
		row, found, err := l.readContent(t, authority)
		if err != nil || !found {
			return err
		}
		if !row.ownedBy(authority) {
			return ErrConflict
		}
		observation.Existing = &rules.AdmissionDecision{
			Disposition: rules.Accepted, UploadID: row.UploadID, Digest: row.Go.Digest,
		}
		return nil
	})
	if err != nil {
		return rules.AdmissionInput{}, err
	}
	if observation.Existing != nil {
		return observation, nil
	}
	if l.config.AdmissionPolicy == nil {
		return rules.AdmissionInput{}, ErrAdmissionPolicy
	}
	funding, err := l.config.AdmissionPolicy.Funding(ctx, a, authority)
	if err != nil {
		return rules.AdmissionInput{}, err
	}
	return rules.AdmissionInput{
		OwnKey: funding.OwnKey, Exhausted: funding.Exhausted,
		EntitlementGeneration: funding.EntitlementGeneration, AlreadyPaid: funding.AlreadyPaid,
	}, a.Err()
}

// BindAdmission durably binds a prepared upload to its content and owner epoch.
// A replay of the same digest returns the original public handle and timestamp.
func (l *Ledger) BindAdmission(
	ctx context.Context, a queue.Admitting, receipt batch.AdmissionReceipt,
) (batch.AdmissionReceipt, error) {
	return l.BindSourceAdmission(ctx, a, receipt, nil)
}

// BindSourceAdmission proves canonical receipts inside the binding transaction.
func (l *Ledger) BindSourceAdmission(ctx context.Context, a queue.Admitting, receipt batch.AdmissionReceipt, sources []batch.Authority) (batch.AdmissionReceipt, error) {
	auth := receipt.Authority
	if _, err := docstore.Doc("uploads", auth.UploadID); err != nil {
		return batch.AdmissionReceipt{}, err
	}
	if receipt.Digest == "" || receipt.Accepted.IsZero() {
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
		var row contentRow
		found, readErr := t.read(ref, &row)
		switch {
		case readErr != nil:
			return readErr
		case found && row.ownedBy(auth) && row.Go.Digest == receipt.Digest:
			bound = row.admission(auth)
			return nil
		case found:
			return ErrConflict
		}
		for _, source := range sources {
			if source.Owner != auth.Owner || source.PrivacyGeneration != auth.PrivacyGeneration {
				return batch.ErrSourceAliasChanged
			}
			if checkErr := l.checkSourceCanonical(t, source); checkErr != nil {
				return checkErr
			}
		}
		bound = receipt
		t.counts.writes++
		return t.tx.Create(ref, newContent(receipt))
	})
	if err != nil {
		return batch.AdmissionReceipt{}, err
	}
	return bound, nil
}

func newContent(receipt batch.AdmissionReceipt) map[string]any {
	auth := receipt.Authority
	status := batch.PhoneStatus{Poll: rules.PhonePoll{
		Access: rules.PollAllowed, JobID: auth.UploadID, Status: rules.PhoneQueued,
		Lane: receipt.Lane, TotalFiles: receipt.TotalFiles, TotalSegments: receipt.TotalSegments,
		PollAfterMS: 3000, Errors: []string{},
	}}
	return map[string]any{
		"engine":             goEngine,
		"engine_epoch":       auth.Owner.Epoch,
		"privacy_generation": auth.PrivacyGeneration,
		"job_id":             auth.UploadID,
		"status":             "processing",
		"dispatch_protocol":  "batch_v1",
		"updated_at":         receipt.Accepted,
		"expires_at":         receipt.Accepted.AddDate(0, 0, ledgerRetentionDays),
		"batch_go":           goContent{Digest: receipt.Digest, Accepted: receipt.Accepted, Status: status.LedgerFields(), StatusSubjects: auth.ConversationIDs},
	}
}

// FindAdmission looks up the receipt for this exact preparation under the live fence.
func (l *Ledger) FindAdmission(
	ctx context.Context, g queue.Guarded, authority batch.Authority,
) (batch.AdmissionReceipt, bool, error) {
	var receipt batch.AdmissionReceipt
	err := l.workTxn(ctx, g, authority.Owner.ID, func(t transaction) error {
		receipt = batch.AdmissionReceipt{}
		if err := l.check(t, authority); err != nil {
			return err
		}
		row, found, err := l.readContent(t, authority)
		if err != nil || !found || row.UploadID != authority.UploadID {
			return err
		}
		if !row.ownedBy(authority) {
			return ErrConflict
		}
		receipt = row.admission(authority)
		return nil
	})
	if err != nil {
		return batch.AdmissionReceipt{}, false, err
	}
	return receipt, receipt.Digest != "", nil
}
