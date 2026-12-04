// Package batchconv executes a batch projection part against its Firestore snapshot.
package batchconv

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"maps"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Errors classify a refused or stale projection attempt.
var (
	ErrPrivacy        = errors.New("batchconv: privacy authority refused assignment")
	ErrTombstone      = errors.New("batchconv: conversation deleted")
	ErrPin            = errors.New("batchconv: engine pin changed")
	ErrReplayConflict = errors.New("batchconv: part receipt conflicts")
	ErrPlan           = errors.New("batchconv: invalid assignment plan")
	ErrDiscovery      = errors.New("batchconv: owner-scoped query unavailable")
)

// Store uses the same content ledger, pin namespace and codec as batch intake.
type Store struct {
	Docs             *docstore.Store
	Codec            crypt.Codec
	Clock            clock.Clock
	SummaryLane      string
	Meter            batch.Meter
	OwnerCollection  string
	LedgerCollection string
}

// Use the split ports for callers that already have a versioned read set.
var _ batch.ProjectionWrites = Store{}

// ApplyWriteGroup validates the full read set and commits a preplanned group.
func (s Store) ApplyWriteGroup(ctx context.Context, g queue.Guarded, group batch.ConversationWriteGroup) (batch.AssignmentReceipt, error) {
	if group.Receipt.Digest == "" {
		return batch.AssignmentReceipt{}, ErrPlan
	}
	return s.apply(ctx, g, group.ID, group.Receipt.Digest, func(r *Reader) (batch.ConversationWriteGroup, error) {
		return group, r.validateReadSet(group.ReadSet)
	})
}

// ReadAssignment returns a previously committed part without replanning it.
func (s Store) ReadAssignment(ctx context.Context, g queue.Guarded, id batch.EffectID) (batch.AssignmentReceipt, bool, error) {
	result, err := s.apply(ctx, g, id, "", nil)
	return result, result.Digest != "", err
}

type planner func(*Reader) (batch.ConversationWriteGroup, error)

func (s Store) apply(ctx context.Context, g queue.Guarded, id batch.EffectID, digest string, plan planner) (batch.AssignmentReceipt, error) {
	refs, err := s.partRefs(id)
	if err != nil {
		return batch.AssignmentReceipt{}, err
	}
	var result batch.AssignmentReceipt
	err = s.fenced(ctx, g, id.Authority.Owner.ID, func(r *Reader) error {
		var runErr error
		result, runErr = r.apply(id, refs, digest, plan)
		return runErr
	})
	if err != nil {
		return batch.AssignmentReceipt{}, err
	}
	return result, nil
}

func (s Store) fenced(ctx context.Context, g queue.Guarded, owner string, fn func(*Reader) error) error {
	if err := guard(g, owner); err != nil {
		return err
	}
	if s.Docs == nil {
		return ErrPlan
	}
	counts := map[string]int{"docstore.Fenced": 1}
	attempts := 0
	clk := s.Clock
	if clk == nil {
		clk = clock.System{}
	}
	now := clk.Now()
	lane := s.SummaryLane
	if lane == "" {
		lane = "batch"
	}
	err := s.Docs.Fenced(ctx, g, owner, func(tx *docstore.Tx) error {
		if attempts > 0 {
			counts["docstore.Fenced"]++
		}
		attempts++
		return fn(newReader(tx, owner, s.Codec, counts, now, lane))
	})
	s.observeReads(g, counts)
	return err
}

func (s Store) observeReads(g queue.Guarded, counts map[string]int) {
	if s.Meter == nil {
		return
	}
	for caller, n := range counts {
		s.Meter.ObserveWork(g, batch.Measurement{Caller: caller, Store: "firestore", Operation: "read", Count: n})
	}
}

func guard(g queue.Guarded, owner string) error {
	if err := g.Err(); err != nil {
		return err
	}
	if g.Tenant() != owner {
		return docstore.ErrOwnerMismatch
	}
	return nil
}

type partRefs struct {
	owner, privacy, global, pin, ledger docstore.Ref
	receiptKey                          string
}

func (s Store) partRefs(id batch.EffectID) (partRefs, error) {
	if s.Docs == nil || id.Authority.Owner.Epoch <= 0 || id.Authority.PrivacyGeneration < 0 ||
		id.Authority.UploadID == "" || id.SegmentID == "" || strings.Contains(id.SegmentID, ":") || id.PartID == "" || strings.Contains(id.PartID, ":") || len(id.Authority.Owner.ID) > 256 {
		return partRefs{}, ErrPlan
	}
	ownerID := id.Authority.Owner.ID
	sum := sha256.Sum256([]byte(ownerID))
	key := hex.EncodeToString(sum[:])
	owner, ownerErr := docstore.Doc("users", ownerID)
	privacy, privacyErr := docstore.Doc("batch_pipeline_privacy", key)
	global, globalErr := docstore.Doc("batch_pipeline_privacy_global", "epoch")
	pin, pinErr := docstore.Doc(s.OwnerCollection, key)
	ledger, ledgerErr := docstore.Doc("users", ownerID, s.LedgerCollection, id.Authority.ContentID)
	return partRefs{owner: owner, privacy: privacy, global: global, pin: pin, ledger: ledger, receiptKey: id.SegmentID + ":" + id.PartID},
		errors.Join(ownerErr, privacyErr, globalErr, pinErr, ledgerErr)
}

func (r *Reader) apply(id batch.EffectID, refs partRefs, digest string, plan planner) (batch.AssignmentReceipt, error) {
	if err := r.checkAccount(id.Authority, refs); err != nil {
		return batch.AssignmentReceipt{}, err
	}
	ledger, err := r.read(refs.ledger, "projection.ledger")
	if err != nil {
		return batch.AssignmentReceipt{}, err
	}
	if !ledgerBound(ledger.fields, id.Authority) {
		return batch.AssignmentReceipt{}, ErrPrivacy
	}
	if fenceErr := r.checkIDs(id.Authority.ConversationIDs); fenceErr != nil {
		return batch.AssignmentReceipt{}, fenceErr
	}
	batchGo, parts, err := receiptMaps(ledger.fields)
	if err != nil {
		return batch.AssignmentReceipt{}, err
	}
	if existing, ok := parts[refs.receiptKey]; ok {
		return r.replay(id, digest, existing)
	}
	if plan == nil {
		return batch.AssignmentReceipt{}, nil
	}
	next, err := plan(r)
	if err != nil {
		return batch.AssignmentReceipt{}, err
	}
	if !samePart(next.ID, id) || next.Receipt.Digest == "" {
		return batch.AssignmentReceipt{}, ErrPlan
	}
	if invalid := validateDisposition(next); invalid != nil {
		return batch.AssignmentReceipt{}, invalid
	}
	if writeErr := r.writeGroup(next); writeErr != nil {
		return batch.AssignmentReceipt{}, writeErr
	}
	parts[refs.receiptKey] = encodeReceipt(next.Receipt, r.now)
	batchGo["parts"] = parts
	receipt := next.Receipt
	receipt.ID, receipt.Changed = id, true
	err = r.tx.Update(refs.ledger, map[string]any{"batch_go": batchGo})
	return receipt, err
}

func ledgerBound(row map[string]any, auth batch.Authority) bool {
	goState := value[map[string]any](row, "batch_go")
	return value[string](row, "engine") == "go" && value[int64](row, "engine_epoch") == auth.Owner.Epoch &&
		value[int64](row, "privacy_generation") == auth.PrivacyGeneration &&
		value[string](row, "job_id") == auth.UploadID && value[string](row, "status") != "owner_cancelled" &&
		value[string](goState, "admission_digest") != "" && !value[time.Time](goState, "accepted_at").IsZero()
}

func samePart(a, b batch.EffectID) bool {
	return a.SegmentID == b.SegmentID && a.PartID == b.PartID && a.Authority.Owner == b.Authority.Owner &&
		a.Authority.ContentID == b.Authority.ContentID && a.Authority.UploadID == b.Authority.UploadID &&
		a.Authority.PrivacyGeneration == b.Authority.PrivacyGeneration
}

func receiptMaps(ledger map[string]any) (map[string]any, map[string]any, error) {
	group, err := mapField(ledger, "batch_go")
	if err != nil {
		return nil, nil, err
	}
	parts, err := mapField(group, "parts")
	return group, parts, err
}

func mapField(row map[string]any, key string) (map[string]any, error) {
	raw, exists := row[key]
	if !exists {
		return make(map[string]any), nil
	}
	fields, ok := raw.(map[string]any)
	if !ok {
		return nil, ErrReplayConflict
	}
	return maps.Clone(fields), nil
}

func value[T any](row map[string]any, key string) T {
	if result, ok := row[key].(T); ok {
		return result
	}
	var zero T
	return zero
}

func asMap(raw any) map[string]any {
	if row, ok := raw.(map[string]any); ok {
		return row
	}
	return nil
}
