package updates

import (
	"context"
	"crypto/subtle"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// ControlStore commits changes to the global release registry.
type ControlStore interface {
	CaptureBeta(context.Context, apix.Call, string) (int64, error)
	CommitBeta(context.Context, apix.Call, rules.Manifest, int64, time.Time) (any, bool, error)
	PromoteStable(context.Context, apix.Call, rules.StableChange, time.Time) (object, error)
	Admission(context.Context, apix.Call, string, *bool, time.Time) (int64, error)
	PublishPreview(context.Context, apix.Call, object, *int64, time.Time) (object, object, error)
	DelistPreview(context.Context, apix.Call, string, int64) (*int64, error)
}

// CandidateSource verifies the signed evidence of a reserved Beta build.
type CandidateSource interface {
	Signed(context.Context, apix.Call, string, time.Time, bool) (rules.Manifest, bool)
}

// Publisher handles cache invalidation and the rollback transaction with its precommit fence.
type Publisher interface {
	Incident(context.Context, apix.Call, object, rules.Manifest, time.Time) (any, error)

	InvalidateBeta(context.Context, apix.Call) error
	InvalidateStable(context.Context, apix.Call) error
}

type control struct {
	source    CandidateSource
	publisher Publisher
	store     ControlStore
	clock     clock.Clock
}

const (
	incidentPath  = "/v2/desktop/beta/breakglass"
	candidatePath = "/v2/desktop/beta/promote-candidate"
	stablePath    = "/v2/desktop/channels/promote"
	reservePath   = "/v2/desktop/beta/candidates/reserve"
	admissionPath = "/v2/desktop/beta/admission"
	publishPath   = "/v2/desktop/previews/publish"
	delistPath    = "/v2/desktop/previews/{slug}"
)

// Control keeps publisher credentials and write bindings out of the public feed unit.
func Control(store ControlStore, cache Publisher, source CandidateSource, c clock.Clock, beta, preview string) apix.Unit {
	u := control{source, cache, store, c}
	signed := public(apix.DomainDesktopUpdates, apix.SurfaceDesktopUpdate, apix.EffectMutation)
	signed.Auth = []apix.AuthClass{apix.AuthSignedToken}
	signed.Headers = []string{"Content-Type"}
	signed.MaxBodyBytes = 1 << 20
	signed.JSONBody = true
	admin := signed
	admin.Auth = []apix.AuthClass{apix.AuthAdminKey}
	return apix.Unit{Name: "desktop-control", Reasons: []apix.Reason{ReasonRegistryConflict, ReasonStoreUnavailable}, Routes: []apix.Route{
		{Method: "POST", Pattern: incidentPath, Policy: admin, Handle: apix.Typed(controlBody(incidentPath), u.breakglass, encodeObject)},
		{Method: "POST", Pattern: candidatePath, Policy: signed, Verify: publisher(beta, candidatePath), Handle: apix.Typed(controlBody(candidatePath), u.candidate, encodeObject)},
		{Method: "POST", Pattern: stablePath, Policy: admin, Handle: apix.Typed(controlBody(stablePath), u.promote, encodeObject)},
		{Method: "POST", Pattern: reservePath, Policy: signed, Verify: publisher(beta, reservePath), Handle: apix.Typed(controlBody(reservePath), u.reserve, encodeObject)},
		{Method: "PUT", Pattern: admissionPath, Policy: admin, Handle: apix.Typed(controlBody(admissionPath), u.admission, encodeObject)},
		{Method: "POST", Pattern: publishPath, Policy: signed, Verify: publisher(preview, publishPath), Handle: apix.Typed(controlBody(publishPath), u.publish, created)},
		{Method: "DELETE", Pattern: delistPath, Policy: signed, Verify: publisher(preview, delistPath), Handle: apix.Typed(controlBody(delistPath), u.delist, encodeObject)},
	}}
}

func created(v object) apix.Output { return apix.Output{Status: 201, Body: v} }

func publisher(secret, path string) apix.SignedVerifier {
	return func(in apix.Input, _ time.Time) (apix.Principal, *apix.Error) {
		key := in.Header("Secret-Key")
		if path == reservePath || path == candidatePath {
			var ok bool
			key, ok = strings.CutPrefix(in.Header("Authorization"), "Bearer ")
			if !ok {
				key = ""
			}
		} else if len(in.HeaderValues("Secret-Key")) == 0 {
			issue := apix.Issue{Type: "missing", Loc: []any{"header", "secret-key"}, Msg: "Field required"}
			_, err := controlBody(path, issue)(in)
			return apix.Principal{}, err
		}
		if secret != "" && subtle.ConstantTimeCompare([]byte(secret), []byte(key)) == 1 {
			return apix.Principal{Class: apix.AuthSignedToken}, nil
		}
		if _, err := controlBody(path)(in); err != nil {
			return apix.Principal{}, err
		}
		if path == reservePath || path == candidatePath {
			return apix.Principal{}, &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: "Unauthorized"}
		}
		action := "publish"
		if path == delistPath {
			action = "delist"
		}
		return apix.Principal{}, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "You are not authorized to " + action + " desktop previews"}
	}
}

func (u control) now() time.Time { return u.clock.Now().UTC().Truncate(time.Microsecond) }

func (u control) reserve(ctx context.Context, c apix.Call, r controlRequest) (object, error) {
	n, err := u.store.Admission(ctx, c, r.tag, nil, u.now())
	if err != nil {
		return nil, registryError(err)
	}
	return object{"tag": r.tag, "generation": n}, nil
}
func (u control) admission(ctx context.Context, c apix.Call, r controlRequest) (object, error) {
	n, err := u.store.Admission(ctx, c, "", &r.enabled, u.now())
	if err != nil {
		return nil, registryError(err)
	}
	return object{"promotion_enabled": r.enabled, "generation": n}, nil
}
func (u control) publish(ctx context.Context, c apix.Call, r controlRequest) (object, error) {
	m, p, err := u.store.PublishPreview(ctx, c, r.fields, r.expected, u.now())
	if err != nil {
		return nil, registryError(err)
	}
	if t, ok := p["updated_at"].(time.Time); ok {
		p["updated_at"] = rules.PyISOFormat(t)
	}
	return object{"success": true, "manifest": m, "pointer": p}, nil
}
func (u control) delist(ctx context.Context, c apix.Call, r controlRequest) (object, error) {
	slug, refused := rules.PreviewSlug(r.slug)
	if refused != nil {
		return nil, registryError(refused)
	}
	n, err := u.store.DelistPreview(ctx, c, slug, *r.expected)
	if err != nil {
		return nil, registryError(err)
	}
	return object{"success": true, "slug": slug, "deleted": n != nil, "generation": n}, nil
}

func betaError(err error) error {
	if _, ok := errors.AsType[*rules.RefusalError](err); ok {
		return conflict("Beta candidate promotion conflict")
	}
	return registryError(err)
}

func (u control) candidate(ctx context.Context, call apix.Call, r controlRequest) (object, error) {
	generation, err := u.store.CaptureBeta(ctx, call, r.tag)
	if err != nil {
		return nil, betaError(err)
	}
	m, ok := u.source.Signed(ctx, call, r.tag, u.now(), false)
	if !ok {
		return nil, &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: "Beta candidate rejected"}
	}
	n, retry, err := u.store.CommitBeta(ctx, call, m, generation, u.now())
	if err != nil {
		return nil, betaError(err)
	}
	if err = u.publisher.InvalidateBeta(ctx, call); err != nil {
		return nil, registryError(err)
	}
	return object{"tag": r.tag, "release_id": r.tag, "generation": n, "idempotent": retry}, nil
}
