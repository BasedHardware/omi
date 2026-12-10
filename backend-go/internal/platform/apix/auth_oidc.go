package apix

import (
	"context"
	"errors"
	"strings"

	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

// OIDCConfig names the one internal caller a server accepts.
type OIDCConfig struct {
	// Audience is the audience the identity token must carry.
	Audience string
	// Invoker is the service account email the token must belong to.
	Invoker string
}

// TokenValidator verifies a Google-signed identity token for an audience. idtoken.Validate
// is the production implementation.
type TokenValidator func(ctx context.Context, token, audience string) (*idtoken.Payload, error)

// InternalOIDC authenticates AuthInternalOIDC: a Google-signed identity token whose
// audience is this service and whose verified email is the configured invoker. It is the
// one implementation of verify_configured_cloud_tasks_oidc
// (backend/utils/cloud_tasks.py:745-776) and its copies.
//
// A server with no audience or invoker configured is not an internal target: every such
// request is refused, as in Python.
type InternalOIDC struct {
	cfg      OIDCConfig
	validate TokenValidator
}

// NewInternalOIDC returns the authenticator.
func NewInternalOIDC(cfg OIDCConfig, validate TokenValidator) (*InternalOIDC, error) {
	if validate == nil {
		return nil, errors.New("apix: internal OIDC needs a token validator")
	}
	return &InternalOIDC{cfg: cfg, validate: validate}, nil
}

// Authenticate implements Authenticator for AuthInternalOIDC.
func (o *InternalOIDC) Authenticate(ctx context.Context, _ AuthClass, in Input) (Principal, *Error) {
	if o.cfg.Audience == "" || o.cfg.Invoker == "" {
		return Principal{}, errorFrom(rules.OIDCRefused(rules.OIDCNotConfigured))
	}
	token, found := strings.CutPrefix(in.Header("Authorization"), "Bearer ")
	if !found {
		return Principal{}, errorFrom(rules.OIDCRefused(rules.OIDCMissingBearer))
	}
	payload, err := o.validate(ctx, token, o.cfg.Audience)
	if err != nil || payload == nil {
		// A bad token and a failed certificate fetch are both a refusal: never an acceptance.
		return Principal{}, errorFrom(rules.OIDCRefused(rules.OIDCInvalidToken))
	}
	email, isText := payload.Claims["email"].(string)
	verified, isBool := payload.Claims["email_verified"].(bool)
	if !isText || !isBool || !rules.OIDCIdentity(email, verified, o.cfg.Invoker) {
		return Principal{}, errorFrom(rules.OIDCRefused(rules.OIDCUnexpectedIdentity))
	}
	return Principal{Class: AuthInternalOIDC}, nil
}
