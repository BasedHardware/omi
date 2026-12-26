package appsstore

import (
	"context"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const summaryKey = "conversation_summary_app_ids"

// AdminAuth narrows the admin credential to FastAPI's required secret-key header.
type AdminAuth struct{ Admin apix.Authenticator }

// Authenticate keeps other admin routes on their existing verifier.
func (a AdminAuth) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	pending := in.URLPath == "/v1/apps/public/unapproved"
	if !pending && in.URLPath != "/v1/summary-app-ids" && !strings.HasPrefix(in.URLPath, "/v1/summary-app-ids/") {
		return a.Admin.Authenticate(ctx, class, in)
	}
	values := in.HeaderValues("Secret-Key")
	if len(values) == 0 {
		return apix.Principal{}, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"header", "secret-key"}, Msg: "Field required"})
	}
	get := in.Header
	in.Header = func(name string) string {
		if strings.EqualFold(name, "X-Admin-Key") {
			return ""
		}
		if strings.EqualFold(name, "Secret-Key") {
			return values[0]
		}
		return get(name)
	}
	p, denied := a.Admin.Authenticate(ctx, class, in)
	if denied != nil {
		detail := "Forbidden"
		if pending {
			detail = "You are not authorized to perform this action"
		}
		return apix.Principal{}, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: detail}
	}
	return p, nil
}

// SummaryApps returns the set in Redis order.
func (s *Store) SummaryApps(ctx context.Context, c apix.Call) ([]string, error) {
	if err := c.Err(); err != nil {
		return nil, err
	}
	return s.redis.SMembers(ctx, summaryKey)
}

// ChangeSummary reports whether the set changed.
func (s *Store) ChangeSummary(ctx context.Context, c apix.Call, id string, add bool) (bool, error) {
	if err := c.Err(); err != nil {
		return false, err
	}
	command := "SREM"
	if add {
		command = "SADD"
	}
	result, err := s.redis.Do(ctx, command, summaryKey, id)
	return result.Int != 0, err
}
