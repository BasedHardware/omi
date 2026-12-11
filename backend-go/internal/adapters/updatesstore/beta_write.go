package updatesstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const controlID = "control"

func controlFields(c rules.Control) map[string]any {
	fields := map[string]any{
		"schema_version": 1, "promotion_enabled": c.PromotionEnabled, "control_generation": c.ControlGeneration,
		"latest_reserved_tag": nil, "latest_reserved_build_number": nil, "latest_reserved_at": nil, "admission_updated_at": c.UpdatedAt,
	}
	if c.ReservedTag != "" {
		fields["latest_reserved_tag"] = c.ReservedTag
		fields["latest_reserved_build_number"] = c.ReservedBuild
		fields["latest_reserved_at"] = c.ReservedAt
	}
	return fields
}

func readControl(fields map[string]any, found bool, err error) (*rules.Control, error) {
	if err != nil || !found {
		return nil, err
	}
	control, refused := rules.ReadControl(fields)
	if refused != nil {
		return nil, refused
	}
	return &control, nil
}

func (r *Registry) changeControl(ctx context.Context, call apix.Call, decide func(*rules.Control, time.Time) (rules.Control, bool, *rules.RefusalError)) (rules.Control, error) {
	ref, pathErr := docstore.Doc(controlCollection, controlID)
	if pathErr != nil {
		return rules.Control{}, pathErr
	}
	var result rules.Control
	err := r.tx(ctx, call, func(tx *docstore.GlobalTx) error {
		current, err := readControl(txRead(tx, ref))
		if err != nil {
			return err
		}
		next, changed, refused := decide(current, r.clock.Now())
		if refused != nil {
			return refused
		}
		result = next
		if !changed {
			return nil
		}
		return tx.Set(ref, controlFields(next))
	})
	return result, err
}

// Reserve fences the candidate before GitHub publishes it.
func (r *Registry) Reserve(ctx context.Context, call apix.Call, tag string) (rules.Control, error) {
	return r.changeControl(ctx, call, func(current *rules.Control, now time.Time) (rules.Control, bool, *rules.RefusalError) {
		return rules.Reserve(current, tag, now)
	})
}

// SetAdmission changes the server-owned Beta promotion switch.
func (r *Registry) SetAdmission(ctx context.Context, call apix.Call, enabled bool) (rules.Control, error) {
	return r.changeControl(ctx, call, func(current *rules.Control, now time.Time) (rules.Control, bool, *rules.RefusalError) {
		return rules.SetAdmission(current, enabled, now)
	})
}

func checkAdmission(control *rules.Control, tag string, captured *int64) error {
	switch rules.Admit(control, tag, captured) {
	case rules.Admitted:
		return nil
	case rules.AdmissionUnavailable:
		return refusal(rules.RefusalPrecondition, "admission_absent")
	case rules.AdmissionDisabled:
		return refusal(rules.RefusalPrecondition, "admission_disabled")
	case rules.AdmissionOtherCandidate:
		return refusal(rules.RefusalState, "reservation_mismatch")
	case rules.AdmissionGenerationChanged:
		return refusal(rules.RefusalState, "admission_changed")
	}
	return refusal(rules.RefusalState, "admission_unknown")
}

// CaptureAdmission checks the active reservation before any GitHub work.
func (r *Registry) CaptureAdmission(ctx context.Context, call apix.Call, tag string) (int64, error) {
	control, err := readControl(r.docs.read(ctx, call, controlCollection, controlID))
	if err != nil {
		return 0, err
	}
	if err := checkAdmission(control, tag, nil); err != nil {
		return 0, err
	}
	return control.ControlGeneration, nil
}

type betaRefs struct {
	control, pointer, target docstore.Ref
}

func betaDocuments(id string) (betaRefs, error) {
	control, err := docstore.Doc(controlCollection, controlID)
	if err != nil {
		return betaRefs{}, err
	}
	pointer, err := docstore.Doc(channelsCollection, "macos-beta")
	if err != nil {
		return betaRefs{}, err
	}
	target, err := docstore.Doc(manifestsCollection, id)
	return betaRefs{control: control, pointer: pointer, target: target}, err
}

// Admit compares the captured reservation and moves only Beta on normal evidence.
func (r *Registry) Admit(ctx context.Context, call apix.Call, m rules.Manifest, captured int64) (updates.AdmissionReceipt, error) {
	refs, err := betaDocuments(m.ReleaseID())
	if err != nil {
		return updates.AdmissionReceipt{}, err
	}
	var receipt updates.AdmissionReceipt
	var fields map[string]any
	err = r.tx(ctx, call, func(tx *docstore.GlobalTx) error {
		var txErr error
		receipt, fields, txErr = admitCandidate(tx, refs, m, captured, r.clock.Now())
		return txErr
	})
	if err == nil {
		// Beta identity looks up its installer in the raw GitHub release projection.
		if clearErr := r.pointers.cache.cache.del(ctx, feedPath(updates.FeedDesktop)); clearErr != nil {
			r.pointers.cache.observe(EventCacheWriteFailed)
		}
		r.publishPointer(ctx, call, rules.Beta, m, fields)
	}
	return receipt, err
}

func admitCandidate(tx *docstore.GlobalTx, refs betaRefs, m rules.Manifest, captured int64, at time.Time) (updates.AdmissionReceipt, map[string]any, error) {
	var receipt updates.AdmissionReceipt
	control, err := readControl(txRead(tx, refs.control))
	if err != nil {
		return receipt, nil, err
	}
	if refused := checkAdmission(control, m.ReleaseID(), &captured); refused != nil {
		return receipt, nil, refused
	}
	stored, exists, err := txManifest(tx, refs.target)
	if err != nil {
		return receipt, nil, err
	}
	if exists && !stored.Equal(m) {
		return receipt, nil, refusal(rules.RefusalImmutable, "manifest_collision")
	}
	current, found, err := txRead(tx, refs.pointer)
	if err != nil {
		return receipt, nil, err
	}
	move := rules.Move{Transition: rules.Promote, Platform: rules.MacOS, Channel: rules.Beta, ReleaseID: m.ReleaseID()}
	next, changed, refused := rules.BuildPointer(storedPointer(current, found), m, move, at)
	if refused != nil {
		return receipt, nil, refused
	}
	fields := current
	if changed {
		fields = pointerFields(next)
	}
	generation, ok := pointerGeneration(fields)
	if !ok {
		return receipt, nil, refusal(rules.RefusalParameter, "generation_form")
	}
	receipt = updates.AdmissionReceipt{Generation: generation, Idempotent: exists && !changed}
	err = writeAdmission(tx, refs, m, fields, exists, changed)
	return receipt, fields, err
}

func writeAdmission(tx *docstore.GlobalTx, refs betaRefs, m rules.Manifest, fields map[string]any, manifestExists, pointerChanged bool) error {
	if !manifestExists {
		if err := tx.Create(refs.target, m.Fields()); err != nil {
			return err
		}
	}
	if pointerChanged {
		return tx.Set(refs.pointer, fields)
	}
	return nil
}

// Breakglass writes one incident audit, pauses admission, and moves Beta atomically.
func (r *Registry) Breakglass(ctx context.Context, call apix.Call, incident rules.Incident, emergency *rules.Manifest) (int64, error) {
	if refused := rules.CheckIncident(incident); refused != nil {
		return 0, refused
	}
	refs, err := betaDocuments(incident.TargetReleaseID)
	if err != nil {
		return 0, err
	}
	sum := sha256.Sum256([]byte(incident.RequestID))
	auditRef, err := docstore.Doc(auditsCollection, hex.EncodeToString(sum[:]))
	if err != nil {
		return 0, err
	}
	var result rules.BreakglassResult
	var fields map[string]any
	err = r.tx(ctx, call, func(tx *docstore.GlobalTx) error {
		current, facts, readErr := breakglassFacts(tx, refs, auditRef, incident.TargetReleaseID)
		if readErr != nil {
			return readErr
		}
		facts.Emergency = emergency
		now := r.clock.Now()
		next, refused := rules.DecideBreakglass(incident, facts, now)
		if refused != nil {
			return refused
		}
		result, fields = next, current
		if next.PointerChanged {
			fields = pointerFields(next.Pointer)
		}
		return writeBreakglass(tx, incident, next, fields, now, auditRef, refs)
	})
	if err == nil {
		r.publishPointer(ctx, call, rules.Beta, result.Target, fields)
	}
	return result.Generation, err
}

func breakglassFacts(tx *docstore.GlobalTx, refs betaRefs, auditRef docstore.Ref, targetID string) (map[string]any, rules.BreakglassFacts, error) {
	var facts rules.BreakglassFacts
	rawControl, controlFound, err := txRead(tx, refs.control)
	if err != nil {
		return nil, facts, err
	}
	current, found, err := txRead(tx, refs.pointer)
	if err != nil {
		return nil, facts, err
	}
	_, auditExists, err := txRead(tx, auditRef)
	if err != nil {
		return nil, facts, err
	}
	targetFields, targetFound, err := txRead(tx, refs.target)
	if err != nil {
		return nil, facts, err
	}
	if auditExists {
		return nil, facts, refusal(rules.RefusalState, "request_already_used")
	}
	control, err := readControl(rawControl, controlFound, nil)
	if err != nil {
		return nil, facts, err
	}
	facts = rules.BreakglassFacts{Control: control, Pointer: storedPointer(current, found)}
	if targetFound {
		target, refused := rules.ValidateManifest(targetFields)
		if refused != nil {
			return nil, facts, refused
		}
		if target.ReleaseID() != targetID {
			return nil, facts, refusal(rules.RefusalState, "manifest_identity")
		}
		facts.Stored = &target
	}
	return current, facts, nil
}

func writeBreakglass(tx *docstore.GlobalTx, incident rules.Incident, next rules.BreakglassResult, fields map[string]any, now time.Time, auditRef docstore.Ref, refs betaRefs) error {
	audit := incident.Fields()
	sum := sha256.Sum256([]byte(next.Target.Canonical(false)))
	audit["schema_version"], audit["operation"] = 1, string(incident.Operation)
	audit["platform"], audit["channel"] = string(rules.MacOS), string(rules.Beta)
	audit["target_manifest_sha256"] = "sha256:" + hex.EncodeToString(sum[:])
	audit["resulting_generation"], audit["created_at"] = next.Generation, rules.RFC3339Z(now)
	if err := tx.Create(auditRef, audit); err != nil {
		return err
	}
	if next.CreateTarget {
		if err := tx.Create(refs.target, next.Target.Fields()); err != nil {
			return err
		}
	}
	if err := tx.Set(refs.control, controlFields(next.Paused)); err != nil {
		return err
	}
	return tx.Set(refs.pointer, fields)
}
