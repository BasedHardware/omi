package batchledger

import (
	"context"
	"encoding/hex"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type privacy struct {
	generation  int64
	blocked     bool
	purging     bool
	memoBlocked bool
}

func (t transaction) privacy(uid string) (privacy, error) {
	ref, err := docstore.Doc(privacyCollection, ownerKey(uid))
	if err != nil {
		return privacy{}, err
	}
	var fields map[string]any
	t.counts.privacyReads++
	version, err := t.tx.GetVersion(ref, &fields)
	if err != nil {
		return privacy{}, err
	}
	token, hasToken := fields["memo_token"].(string)
	generation, hasGeneration := fields["generation"].(int64)
	blocked, hasBlocked := fields["blocked"].(bool)
	purging, hasPurging := fields["purging"].(bool)
	memoBlocked, hasMemoBlocked := fields["memo_blocked"].(bool)
	_, hasMemoField := fields["memo_blocked"]
	schema, hasSchema := fields["memo_schema"].(int64)
	if version.IsZero() || !hasSchema || schema != 1 || !hasToken || !validMemoToken(token) ||
		!hasGeneration || generation < 0 || !hasBlocked || !hasPurging || (hasMemoField && !hasMemoBlocked) {
		return privacy{}, ErrPrivacy
	}
	return privacy{generation: generation, blocked: blocked, purging: purging, memoBlocked: memoBlocked}, nil
}

func validMemoToken(token string) bool {
	if len(token) != 32 {
		return false
	}
	_, err := hex.DecodeString(token)
	return err == nil
}

func (t transaction) checkGlobalEpoch() error {
	ref, err := docstore.Doc("batch_pipeline_privacy_global", "epoch")
	if err != nil {
		return err
	}
	var fields map[string]any
	t.counts.privacyReads++
	found, err := t.tx.Get(ref, &fields)
	if err != nil {
		return err
	}
	value, hasValue := fields["value"].(string)
	sequence, hasSequence := fields["seq"].(int64)
	frozen, hasFrozen := fields["frozen"].(bool)
	if !found || !hasValue || len(value) < 16 || len(value) > 64 || !hasSequence || sequence < 0 || !hasFrozen || frozen {
		return ErrPrivacy
	}
	return nil
}

func (t transaction) tombstoned(uid, id string) (bool, error) {
	ref, err := docstore.Doc("users", uid, tombstones, id)
	if err != nil {
		return false, err
	}
	var row map[string]any
	t.counts.privacyReads++
	return t.tx.Get(ref, &row)
}

type pin struct {
	Engine   string `firestore:"batch_engine"`
	Epoch    int64  `firestore:"batch_engine_epoch"`
	Revision int64  `firestore:"revision"`
}

func (l *Ledger) pinRef(uid string) (docstore.Ref, error) {
	return docstore.Doc(l.config.OwnerCollection, ownerKey(uid))
}

func (l *Ledger) checkPin(t transaction, owner batch.Owner) error {
	ref, err := l.pinRef(owner.ID)
	if err != nil {
		return err
	}
	var row pin
	if _, err := t.read(ref, &row); err != nil {
		return err
	}
	if row.Engine != goEngine || row.Epoch != owner.Epoch {
		return ErrPin
	}
	return nil
}

func (l *Ledger) check(t transaction, authority batch.Authority) error {
	if authority.Owner.Epoch <= 0 || authority.PrivacyGeneration < 0 {
		return ErrInput
	}
	if err := t.checkGlobalEpoch(); err != nil {
		return err
	}
	uid := authority.Owner.ID
	row, err := t.privacy(uid)
	if err != nil {
		return err
	}
	if row.blocked || row.purging || row.memoBlocked || row.generation != authority.PrivacyGeneration {
		return ErrPrivacy
	}
	seen := make(map[string]struct{}, len(authority.ConversationIDs))
	for _, id := range authority.ConversationIDs {
		if _, ok := seen[id]; ok {
			continue
		}
		seen[id] = struct{}{}
		deleted, err := t.tombstoned(uid, id)
		if err != nil {
			return err
		}
		if deleted {
			return ErrPrivacy
		}
	}
	return l.checkPin(t, authority.Owner)
}

// CheckPaid validates a fresh Firestore snapshot before a guarded paid operation.
func (l *Ledger) CheckPaid(ctx context.Context, g queue.Guarded, authority batch.Authority) error {
	return l.workTxn(ctx, g, authority.Owner.ID, func(t transaction) error {
		return l.check(t, authority)
	})
}

// CheckExternal verifies the Firestore authorities. The caller verifies the
// external lease token independently in Postgres.
func (l *Ledger) CheckExternal(ctx context.Context, a queue.Admitting, authority batch.Authority) error {
	return l.admissionTxn(ctx, a, authority.Owner.ID, func(t transaction) error {
		return l.check(t, authority)
	})
}
