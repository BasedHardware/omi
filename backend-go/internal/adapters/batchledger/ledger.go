// Package batchledger stores the Firestore side of the batch kernel's admission
// bridge and checks the Firestore fences for work, hand-back, and erasure.
package batchledger

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

var (
	// ErrPrivacy means the current privacy generation or a tombstone refused work.
	ErrPrivacy = errors.New("batchledger: privacy fence refused work")
	// ErrPin means the owner no longer has the expected Go engine epoch.
	ErrPin = errors.New("batchledger: owner pin changed")
	// ErrConflict means the ledger already holds a different claim or receipt.
	ErrConflict = errors.New("batchledger: conflicting content claim or receipt")
	// ErrInput means an invalid or incomplete authority, receipt, or head was supplied.
	ErrInput = errors.New("batchledger: invalid input")
	// ErrEraseUnverified means the scope has no corresponding Firestore fence.
	ErrEraseUnverified = errors.New("batchledger: erase authority not verified")
	// ErrAdmissionPolicy means no authoritative admission funding source was supplied.
	ErrAdmissionPolicy = errors.New("batchledger: admission funding source unavailable")
	// ErrProjectionDeferred means applying new projection effects is outside this kernel cut.
	ErrProjectionDeferred = errors.New("batchledger: projection deferred")
)

const (
	privacyCollection = "batch_pipeline_privacy"
	tombstones        = "deleted_conversations"
	goEngine          = "go"
	pythonEngine      = "python"
)

// AdmissionPolicy observes the authoritative funding facts staged outside
// Firestore's content ledger. Only funding fields of the result are consumed.
type AdmissionPolicy interface {
	Funding(ctx context.Context, a queue.Admitting, authority batch.Authority) (rules.AdmissionInput, error)
}

// CancelContent resolves an owner-scoped upload handle to its prepared content ID.
type CancelContent interface {
	ContentForUpload(ctx context.Context, a queue.Admitting, scope batch.EraseScope) (string, error)
}

// Config selects the collections used by Python in the same database and the
// authority sources that cannot be derived from the ledger alone.
type Config struct {
	OwnerCollection   string
	ContentCollection string
	AdmissionPolicy   AdmissionPolicy
	CancelContent     CancelContent
	CompletionBilling CompletionBilling
	FairUse           FairUseRecorder
}

// Ledger uses the canonical content ledger and owner pin in the configured database.
type Ledger struct {
	docs   *docstore.Store
	clock  clock.Clock
	meter  batch.Meter
	config Config
}

// New constructs the Firestore adapter. The caller supplies the stage-specific collections.
func New(docs *docstore.Store, clk clock.Clock, meter batch.Meter, config Config) (*Ledger, error) {
	if docs == nil || clk == nil || config.OwnerCollection == "" || config.ContentCollection == "" {
		return nil, ErrInput
	}
	return &Ledger{docs: docs, clock: clk, meter: meter, config: config}, nil
}

var (
	_ batch.AdmissionLedger = (*Ledger)(nil)
	_ batch.Ledger          = (*Ledger)(nil)
	_ batch.EraseAuthority  = (*Ledger)(nil)
)

func ownerKey(uid string) string {
	hash := sha256.Sum256([]byte(uid))
	return hex.EncodeToString(hash[:])
}

func (l *Ledger) contentRef(uid, contentID string) (docstore.Ref, error) {
	return docstore.Doc("users", uid, l.config.ContentCollection, contentID)
}

func checkOwner(live docstore.Live, owner string) error {
	if err := live.Err(); err != nil {
		return err
	}
	if live.Tenant() != owner {
		return docstore.ErrOwnerMismatch
	}
	return nil
}

type operationCounts struct {
	privacyReads int
	otherReads   int
	writes       int
}

func (c operationCounts) measurements() []batch.Measurement {
	items := []batch.Measurement{
		{Caller: "batchledger", Store: "firestore", Operation: "privacy_read", Count: c.privacyReads},
		{Caller: "batchledger", Store: "firestore", Operation: "read", Count: c.otherReads},
		{Caller: "batchledger", Store: "firestore", Operation: "write", Count: c.writes},
	}
	return slices.DeleteFunc(items, func(m batch.Measurement) bool { return m.Count == 0 })
}

type transaction struct {
	tx     *docstore.Tx
	counts *operationCounts
}

func (t transaction) read(ref docstore.Ref, dst any) (bool, error) {
	t.counts.otherReads++
	return t.tx.Get(ref, dst)
}

// fenced uses the docstore marker read and runs all other authority checks in its
// callback. Counts accumulate across transaction attempts, including absent rows.
func (l *Ledger) fenced(
	ctx context.Context, live docstore.Live, owner string, fn func(transaction) error,
) (operationCounts, error) {
	var counts operationCounts
	if err := checkOwner(live, owner); err != nil {
		return counts, err
	}
	if _, err := docstore.Doc(docstore.MarkerCollection, owner); err != nil {
		return counts, err
	}
	err := l.docs.Fenced(ctx, live, owner, func(tx *docstore.Tx) error {
		counts.privacyReads++ // The platform read the marker before entering this callback.
		return fn(transaction{tx: tx, counts: &counts})
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		counts.privacyReads++ // The final marker refusal preempted the callback.
	}
	return counts, err
}

func (l *Ledger) admissionTxn(
	ctx context.Context, a queue.Admitting, owner string, fn func(transaction) error,
) error {
	counts, err := l.fenced(ctx, a, owner, fn)
	if l.meter != nil {
		for _, m := range counts.measurements() {
			l.meter.ObserveAdmission(a, m)
		}
	}
	return err
}

func (l *Ledger) workTxn(
	ctx context.Context, g queue.Guarded, owner string, fn func(transaction) error,
) error {
	counts, err := l.fenced(ctx, g, owner, fn)
	if l.meter != nil {
		for _, m := range counts.measurements() {
			l.meter.ObserveWork(g, m)
		}
	}
	return err
}
