package actionitemstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// The effects job: one per mutating request (one per chunk for a chunked delete). Its work
// is to make the derived stores of the named items match the stored rows, so it is safe to
// run twice, late, or for a write that never committed.
const (
	// EffectsKind is the job kind's name.
	EffectsKind = "action_item_effects"
	// EffectsFormat is the version of EffectsMeta.
	EffectsFormat = 1
	// EffectsStep is the kind's only step.
	EffectsStep = "reconcile"
	// EffectsSettleAfter is how long after admission a worker must wait before it may
	// settle a job that is still initializing. A Firestore transaction cannot commit more
	// than 270 seconds after it began, so after this the admission can no longer commit.
	EffectsSettleAfter = 300 * time.Second
)

// EffectsDeclaration is the kind's entry in the queue's registry. adapterCauses are the
// causes the worker's adapters can return; the binary supplies them when it wires the kind.
func EffectsDeclaration(adapterCauses ...queue.Cause) queue.Kind {
	return queue.Kind{Name: EffectsKind, Formats: []int{EffectsFormat}, Steps: []string{EffectsStep}, Causes: adapterCauses}
}

// EffectsMeta is the job's input: references only, never task content.
type EffectsMeta struct {
	// IDs are the action items to reconcile.
	IDs []string `json:"ids"`
	// Effects are the derived stores to reconcile, from rules.EffectsOf.
	Effects []string `json:"effects"`
	// VectorIDs restricts description edits to the rows named by the request.
	// A missing list means every ID for jobs carrying the vector effect.
	VectorIDs []string `json:"vector_ids,omitempty"`
	// AdmittedAt is when the request was admitted. A worker that claims the job while it
	// is still initializing yields until AdmittedAt plus EffectsSettleAfter.
	AdmittedAt time.Time `json:"admitted_at"`
	// CompletionMarker is the completion time this request stamped, when it completed a
	// task. The sharer is notified only if the stored row still carries exactly this time.
	CompletionMarker *time.Time `json:"completion_marker,omitempty"`
}

// effectsPlan is what one write tells the effects protocol.
type effectsPlan struct {
	mutation    rules.Mutation
	ids         []string
	vectorIDs   []string
	deduplicate bool
	marker      *time.Time
	// committed runs once the document transaction has committed, changed or not.
	committed func()
	// part distinguishes the jobs of one request that writes in several transactions.
	part int
}

// admission is the effects job one write recorded before it ran.
type admission struct {
	// key is the job's key; empty when the write has no effects to reconcile.
	key string
	// mine is true when this request inserted the job, false when an earlier attempt of the
	// same operation did.
	mine bool
}

// admitEffects records the write's effects job as initializing, before the write can
// commit. From here on a worker revisits the job even if this process dies.
//
// The request capability is not used inside the tenant admission: everything the admission
// needs is computed first.
func (s *Store) admitEffects(ctx context.Context, call apix.Call, plan effectsPlan) (admission, error) {
	effects := rules.EffectsOf(plan.mutation)
	if len(effects) == 0 || len(plan.ids) == 0 {
		return admission{}, nil
	}
	names := make([]string, 0, len(effects))
	for _, effect := range effects {
		if effect == rules.EffectVector && (plan.mutation == rules.MutationUpdate || plan.mutation == rules.MutationSync) && len(plan.vectorIDs) == 0 {
			continue
		}
		names = append(names, string(effect))
	}
	meta, err := json.Marshal(EffectsMeta{
		IDs: plan.ids, Effects: names, VectorIDs: plan.vectorIDs, AdmittedAt: s.clock.Now().UTC(), CompletionMarker: plan.marker,
	})
	if err != nil {
		return admission{}, fmt.Errorf("encode effects job: %w", err)
	}
	tenant := call.Tenant()
	job := queue.NewJob{
		Key: EffectsKey(call, plan.ids, plan.part), Tenant: tenant, Kind: EffectsKind, Format: EffectsFormat,
		Step: EffectsStep, Meta: meta, Initializing: true,
	}
	var admitted admission
	err = s.queue.Tenant(ctx, tenant, func(scope *queue.Scope) error {
		key, mine, recordErr := s.recordEffects(ctx, scope, job, plan.deduplicate)
		admitted = admission{key: key, mine: mine}
		return recordErr
	})
	if err != nil {
		return admission{}, erased(fmt.Errorf("record effects job: %w", err))
	}
	return admitted, nil
}

// settleEffects releases the job after the write returned without error. A job this request
// recorded is removed again when the write committed no change. A job that an earlier
// attempt of the same operation recorded is always activated: that attempt may have
// committed and died before it could.
//
// It is not called when the write failed. A refusal decided before any write would allow
// removing the job, but an error from the commit itself says nothing about whether the
// commit landed; the worker's delayed reconcile is correct in both cases.
func (s *Store) settleEffects(ctx context.Context, tenant string, admitted admission, changed bool) error {
	if admitted.key == "" {
		return nil
	}
	err := s.queue.Tenant(ctx, tenant, func(scope *queue.Scope) error {
		if admitted.mine && !changed {
			return scope.CancelInitialization(ctx, admitted.key)
		}
		return scope.Activate(ctx, admitted.key)
	})
	return erased(err)
}

func erased(err error) error {
	if errors.Is(err, queue.ErrErased) {
		return errors.Join(apix.ErrAccountErased, err)
	}
	return err
}

// EffectsKey is the key of the effects job of one write. A retry that carries the same
// Idempotency-Key and names the same items maps to the same job.
func EffectsKey(call apix.Call, ids []string, part int) string {
	sum := sha256.Sum256([]byte(strings.Join(ids, "\x00")))
	return fmt.Sprintf("%s:%s:%d", EffectsKind, call.Operation("effects:"+hex.EncodeToString(sum[:8])), part)
}

// recordEffects inserts the job and returns its key and whether this call inserted it. When
// the key's job already left admission, an earlier request with the same Idempotency-Key
// finished; this request may still write something different, so it records a job of its
// own under a fresh key.
func (s *Store) recordEffects(ctx context.Context, scope *queue.Scope, job queue.NewJob, deduplicate bool) (key string, mine bool, err error) {
	job.Subject = job.Key
	existing, inserted, err := scope.Enqueue(ctx, job)
	if err != nil || inserted || existing.Initializing || deduplicate {
		return job.Key, inserted, err
	}
	suffix, err := s.cfg.NewID()
	if err != nil {
		return "", false, err
	}
	job.Key += ":" + suffix
	_, inserted, err = scope.Enqueue(ctx, job)
	return job.Key, inserted, err
}
