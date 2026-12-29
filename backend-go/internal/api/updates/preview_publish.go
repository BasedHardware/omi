package updates

import (
	"context"
	"crypto/subtle"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// PreviewPublisher owns the two transactions on preview artifacts and slugs.
type PreviewPublisher interface {
	PublishPreview(context.Context, apix.Call, object, *int64, time.Time) (rules.PreviewManifest, object, error)
	DelistPreview(context.Context, apix.Call, string, int64) (*int64, error)
}

type previewWriter struct {
	store PreviewPublisher
	clock clock.Clock
}

// PreviewControl mounts only the routes authorized by the preview publisher credential.
func PreviewControl(store PreviewPublisher, wall clock.Clock, key string) apix.Unit {
	w := previewWriter{store, wall}
	policy := publisherPolicy()
	return apix.Unit{Name: "desktop-control", Reasons: []apix.Reason{ReasonRegistryConflict, ReasonStoreUnavailable}, Routes: []apix.Route{
		{Method: "DELETE", Pattern: "/v2/desktop/previews/{slug}", Policy: policy, Verify: previewKey(key, "delist"), Handle: apix.Typed(previewInput, w.delist, encodeObject)},
		{Method: "POST", Pattern: "/v2/desktop/previews/publish", Policy: policy, Verify: previewKey(key, "publish"), Handle: apix.Typed(previewInput, w.publish, func(v object) apix.Output { return apix.Output{Status: 201, Body: v} })},
	}}
}

// FastAPI combines a missing required header with request body errors.
func previewKey(secret, action string) apix.SignedVerifier {
	return func(in apix.Input, _ time.Time) (apix.Principal, *apix.Error) {
		if len(in.HeaderValues("Secret-Key")) == 0 {
			_, problem := decodePreviewWrite(in, apix.Issue{Type: "missing", Loc: []any{"header", "secret-key"}, Msg: "Field required"})
			return apix.Principal{}, problem
		}
		if secret == "" || subtle.ConstantTimeCompare([]byte(secret), []byte(in.Header("Secret-Key"))) != 1 {
			if _, problem := previewInput(in); problem != nil {
				return apix.Principal{}, problem
			}
			return apix.Principal{}, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "You are not authorized to " + action + " desktop previews"}
		}
		return apix.Principal{Class: apix.AuthSignedToken}, nil
	}
}

func (w previewWriter) publish(ctx context.Context, c apix.Call, r previewWrite) (object, error) {
	m, p, err := w.store.PublishPreview(ctx, c, r.fields, r.expected, w.clock.Now().UTC().Truncate(time.Microsecond))
	if err != nil {
		return nil, registryError(err)
	}
	pointer := object{}
	for _, field := range []string{"slug", "source_sha", "generation", "updated_at"} {
		if v, present := p[field]; present {
			pointer[field] = v
		}
	}
	if updated, ok := pointer["updated_at"].(time.Time); ok {
		pointer["updated_at"] = rules.PyISOFormat(updated)
	}
	return object{"success": true, "manifest": m.Fields(), "pointer": pointer}, nil
}

func (w previewWriter) delist(ctx context.Context, c apix.Call, r previewWrite) (object, error) {
	slug, invalid := rules.PreviewSlug(r.slug)
	if invalid != nil {
		return nil, registryError(invalid)
	}
	generation, err := w.store.DelistPreview(ctx, c, slug, *r.expected)
	if err != nil {
		return nil, registryError(err)
	}
	return object{"success": true, "slug": slug, "deleted": generation != nil, "generation": generation}, nil
}

func publisherPolicy() apix.Policy {
	policy := public(apix.DomainDesktopUpdates, apix.SurfaceDesktopUpdate, apix.EffectMutation)
	policy.Auth = []apix.AuthClass{apix.AuthSignedToken}
	policy.Headers = []string{"Content-Type"}
	policy.MaxBodyBytes = 1 << 20
	policy.JSONBody = true
	return policy
}
