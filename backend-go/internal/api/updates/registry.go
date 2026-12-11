package updates

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Registry changes global release metadata. None of its documents belongs to an account.
type Registry interface {
	Register(context.Context, apix.Call, rules.Manifest) error
	Release(context.Context, apix.Call, string) (rules.Manifest, bool, error)
	Promote(context.Context, apix.Call, rules.Move) (map[string]any, error)
	Publish(context.Context, apix.Call, rules.PreviewManifest, *int64) (map[string]any, error)
	Delist(context.Context, apix.Call, string, int64) (*int64, error)
}

// BetaRegistry owns reservation, admission and incident writes for macOS Beta.
type BetaRegistry interface {
	Reserve(context.Context, apix.Call, string) (rules.Control, error)
	SetAdmission(context.Context, apix.Call, bool) (rules.Control, error)
	CaptureAdmission(context.Context, apix.Call, string) (int64, error)
	Admit(context.Context, apix.Call, rules.Manifest, int64) (AdmissionReceipt, error)
	Breakglass(context.Context, apix.Call, rules.Incident, *rules.Manifest) (int64, error)
}

// Evidence derives an immutable manifest from independent GitHub evidence.
type Evidence interface {
	Signed(context.Context, apix.Call, string) (rules.Manifest, error)
	Emergency(context.Context, apix.Call, string) (rules.Manifest, error)
}

// AdmissionReceipt describes a committed promotion, including an exact retry.
type AdmissionReceipt struct {
	Generation int64
	Idempotent bool
}

type object = map[string]any

func encodeObject(body object) apix.Output { return apix.Output{Body: body} }

func encodeCreated(body object) apix.Output { return apix.Output{Status: 201, Body: body} }

func conflict(detail string) *apix.Error {
	return &apix.Error{Status: 409, Reason: ReasonRegistryConflict, Detail: detail}
}

func registryError(err error) error {
	if err == nil {
		return nil
	}
	if refused, ok := errors.AsType[*rules.RefusalError](err); ok {
		return conflict(refused.Refusal.Detail())
	}
	return &apix.Error{Status: 503, Reason: ReasonStoreUnavailable, Detail: "Release registry is temporarily unavailable"}
}

func digest(m rules.Manifest) string {
	sum := sha256.Sum256([]byte(m.Canonical(true)))
	return hex.EncodeToString(sum[:])
}

func (u unit) register(ctx context.Context, call apix.Call, raw object) (object, error) {
	manifest, refused := rules.ValidateManifest(raw)
	if refused != nil {
		return nil, registryError(refused)
	}
	if err := u.ports.Registry.Register(ctx, call, manifest); err != nil {
		return nil, registryError(err)
	}
	return object{"success": true, "manifest": manifest.Fields()}, nil
}

func (u unit) release(ctx context.Context, call apix.Call, id string) (object, error) {
	manifest, found, err := u.ports.Registry.Release(ctx, call, strings.TrimSpace(id))
	if err != nil {
		return nil, registryError(err)
	}
	if !found {
		return nil, notFound(ReasonManifestNotFound, "desktop release manifest not found")
	}
	return object{"success": true, "manifest": manifest.Fields(), "manifest_sha256": digest(manifest)}, nil
}

func (u unit) promote(ctx context.Context, call apix.Call, move rules.Move) (object, error) {
	if move.Channel != rules.Stable {
		return nil, conflict("generic channel promotion is stable-only")
	}
	if refused := rules.CheckStablePromotion(move); refused != nil {
		return nil, registryError(refused)
	}
	pointer, err := u.ports.Registry.Promote(ctx, call, move)
	if err != nil {
		return nil, registryError(err)
	}
	if at, ok := pointer["updated_at"].(time.Time); ok {
		pointer["updated_at"] = rules.PyISOFormat(at)
	}
	return object{"success": true, "pointer": pointer}, nil
}

type publishRequest struct {
	fields   object
	expected *int64
}

func (u unit) publish(ctx context.Context, call apix.Call, req publishRequest) (object, error) {
	manifest, refused := rules.NormalizePreview(req.fields, func(slug string) string {
		return rules.PreviewIdentity(sha256.Sum256([]byte(slug)))
	})
	if refused != nil {
		return nil, registryError(refused)
	}
	pointer, err := u.ports.Registry.Publish(ctx, call, manifest, req.expected)
	if err != nil {
		return nil, registryError(err)
	}
	if at, ok := pointer["updated_at"].(time.Time); ok {
		pointer["updated_at"] = rules.PyISOFormat(at)
	}
	return object{"success": true, "manifest": manifest.Fields(), "pointer": pointer}, nil
}

type delistRequest struct {
	slug     string
	expected int64
}

func (u unit) delist(ctx context.Context, call apix.Call, req delistRequest) (object, error) {
	slug, refused := rules.PreviewSlug(strings.TrimSpace(req.slug))
	if refused != nil {
		return nil, registryError(refused)
	}
	generation, err := u.ports.Registry.Delist(ctx, call, slug, req.expected)
	if err != nil {
		return nil, registryError(err)
	}
	return object{"success": true, "slug": slug, "deleted": generation != nil, "generation": generation}, nil
}

func (u unit) reserve(ctx context.Context, call apix.Call, tag string) (object, error) {
	control, err := u.ports.Beta.Reserve(ctx, call, tag)
	if err != nil {
		return nil, registryError(err)
	}
	return object{"tag": control.ReservedTag, "generation": control.ControlGeneration}, nil
}

func (u unit) setAdmission(ctx context.Context, call apix.Call, enabled bool) (object, error) {
	control, err := u.ports.Beta.SetAdmission(ctx, call, enabled)
	if err != nil {
		return nil, registryError(err)
	}
	return object{"promotion_enabled": control.PromotionEnabled, "generation": control.ControlGeneration}, nil
}

func (u unit) admit(ctx context.Context, call apix.Call, tag string) (object, error) {
	generation, err := u.ports.Beta.CaptureAdmission(ctx, call, tag)
	if err != nil {
		return nil, candidateConflict(err)
	}
	manifest, err := u.ports.Evidence.Signed(ctx, call, tag)
	if err != nil || manifest.ReleaseID() != tag {
		return nil, evidenceRejected("Beta candidate rejected")
	}
	receipt, err := u.ports.Beta.Admit(ctx, call, manifest, generation)
	if err != nil {
		return nil, candidateConflict(err)
	}
	return object{"tag": tag, "release_id": tag, "generation": receipt.Generation, "idempotent": receipt.Idempotent}, nil
}

func (u unit) breakglass(ctx context.Context, call apix.Call, incident rules.Incident) (object, error) {
	var emergency *rules.Manifest
	if incident.Operation == rules.Rollout {
		if !incident.NormalPathUnavailable.Set || incident.NormalPathUnavailable.Value == "" {
			return nil, evidenceRejected("Why normal Beta promotion cannot recover in time is required")
		}
		manifest, err := u.ports.Evidence.Emergency(ctx, call, incident.TargetReleaseID)
		if err != nil {
			return nil, evidenceRejected("Emergency Beta candidate rejected")
		}
		emergency = &manifest
	}
	if refused := rules.CheckIncident(incident); refused != nil {
		return nil, registryError(refused)
	}
	generation, err := u.ports.Beta.Breakglass(ctx, call, incident, emergency)
	if err != nil {
		return nil, registryError(err)
	}
	return object{"operation": incident.Operation, "release_id": incident.TargetReleaseID, "generation": generation}, nil
}

func evidenceRejected(detail string) *apix.Error {
	return &apix.Error{Status: 422, Reason: ReasonEvidenceRejected, Detail: detail}
}

func candidateConflict(err error) error {
	if _, ok := errors.AsType[*rules.RefusalError](err); ok {
		return conflict("Beta candidate promotion conflict")
	}
	return registryError(err)
}
