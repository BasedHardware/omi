package batchledger

import (
	"context"
	"encoding/json"
	"errors"
	"slices"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// CompletionBilling adds the existing usage mutations to the ledger
// transaction. A positive charge fails closed without this binding.
type CompletionBilling interface {
	CommitBatchUsage(*docstore.Tx, batch.CompletionReceipt) error
}

func intentPath(sequence int64) string {
	return "batch_go.completion_intents." + strconv.FormatInt(sequence, 10)
}

func decodeCompletion(row contentRow, sequence int64) (batch.CompletionReceipt, bool, error) {
	var receipt batch.CompletionReceipt
	raw, found := row.Go.Intents[strconv.FormatInt(sequence, 10)]
	if !found {
		return receipt, false, nil
	}
	if err := json.Unmarshal(raw, &receipt); err != nil {
		return receipt, false, ErrConflict
	}
	return receipt, true, nil
}

// FindCompletion returns the immutable intent, if a prior attempt prepared it.
func (l *Ledger) FindCompletion(ctx context.Context, g queue.Guarded, auth batch.Authority, sequence int64) (batch.CompletionReceipt, bool, error) {
	var receipt batch.CompletionReceipt
	var found, erased bool
	err := l.workTxn(ctx, g, auth.Owner.ID, func(t transaction) error {
		erased = false
		row, ref, err := l.statusRow(t, auth)
		if err != nil {
			return err
		}
		if row.Go.PrivacyBlocked || row.Status == "owner_cancelled" {
			erased = true
			return nil
		}
		receipt, found, err = decodeCompletion(row, sequence)
		if err != nil || !found {
			return err
		}
		if checkErr := l.check(t, receipt.Authority); errors.Is(checkErr, ErrPrivacy) {
			erased = true
			return redactPhoneStatus(t, ref, row)
		} else {
			return checkErr
		}
	})
	if err == nil && erased {
		return batch.CompletionReceipt{}, false, queue.ErrErased
	}
	return receipt, found, err
}

// PrepareCompletion persists only reference data, freezing the result and
// accounting inputs before fair-use dispatch and final status publication.
func (l *Ledger) PrepareCompletion(ctx context.Context, g queue.Guarded, write batch.CompletionWrite) (batch.CompletionReceipt, error) {
	s := write.Snapshot
	auth := s.Authority
	var receipt batch.CompletionReceipt
	err := l.workTxn(ctx, g, auth.Owner.ID, func(t transaction) error {
		row, ref, err := l.statusRow(t, auth)
		if err != nil {
			return err
		}
		if err := l.check(t, auth); err != nil {
			return err
		}
		if row.Go.PrivacyBlocked || row.Status == "owner_cancelled" {
			return queue.ErrErased
		}
		if prior, found, err := decodeCompletion(row, s.SeenSequence); err != nil || found {
			receipt = prior
			return err
		}
		if s.SeenSequence <= 0 || s.StatusVersion <= 0 || row.Go.StatusVersion > s.StatusVersion || write.Decision.Result == nil {
			return ErrConflict
		}
		receipt = batch.CompletionReceipt{Authority: auth, Sequence: s.SeenSequence, Version: s.StatusVersion,
			Decision: write.Decision, Usage: write.Usage, Status: write.Status}
		raw, err := json.Marshal(receipt)
		if err != nil {
			return err
		}
		t.counts.writes++
		return t.tx.Update(ref, map[string]any{intentPath(receipt.Sequence): raw})
	})
	return receipt, err
}

// CommitCompletion compares the durable intent and applies billing and status
// together. A lost reply cannot bill twice.
func (l *Ledger) CommitCompletion(ctx context.Context, g queue.Guarded, receipt batch.CompletionReceipt) error {
	auth := receipt.Authority
	var erased bool
	err := l.workTxn(ctx, g, auth.Owner.ID, func(t transaction) error {
		erased = false
		row, ref, err := l.statusRow(t, auth)
		if err != nil {
			return err
		}
		if row.Go.PrivacyBlocked || row.Status == "owner_cancelled" {
			erased = true
			return nil
		}
		if checkErr := l.check(t, auth); errors.Is(checkErr, ErrPrivacy) {
			erased = true
			return redactPhoneStatus(t, ref, row)
		} else if checkErr != nil {
			return checkErr
		}
		return l.commitCompletion(t, ref, row, receipt)
	})
	if err == nil && erased {
		return queue.ErrErased
	}
	return err
}

func (l *Ledger) commitCompletion(t transaction, ref docstore.Ref, row contentRow, receipt batch.CompletionReceipt) error {
	stored, found, err := decodeCompletion(row, receipt.Sequence)
	if err != nil || !found || stored.Version != receipt.Version || stored.Decision.Result == nil {
		return ErrConflict
	}
	if row.Go.CompletedVersion >= stored.Version {
		return nil
	}
	if row.Go.StatusVersion > stored.Version {
		return ErrConflict
	}
	if stored.Usage.Commit && stored.Usage.BilledSeconds > 0 {
		if l.config.CompletionBilling == nil {
			return ErrProjectionDeferred
		}
		if err := l.config.CompletionBilling.CommitBatchUsage(t.tx, stored); err != nil {
			return err
		}
	}
	fields := phoneFields(stored.Version, stored.Status, slices.Clone(stored.Authority.ConversationIDs))
	fields["batch_go.completed_version"] = stored.Version
	fields["status"] = string(stored.Status.Poll.Status)
	if stored.Decision.Partial {
		fields["status"] = "partial"
	}
	t.counts.writes++
	return t.tx.Update(ref, fields)
}

var _ batch.ProjectionStatusLedger = (*Ledger)(nil)
