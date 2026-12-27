package appsstore

import (
	"context"
	"errors"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

const summaryKey = "conversation_summary_app_ids"

// AdminAuth narrows the admin credential to FastAPI's required secret-key header.
type AdminAuth struct{ Admin apix.Authenticator }

// Authenticate keeps other admin routes on their existing verifier.
func (a AdminAuth) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	if in.URLPath != "/v1/summary-app-ids" && !strings.HasPrefix(in.URLPath, "/v1/summary-app-ids/") {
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
		return apix.Principal{}, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "Forbidden"}
	}
	return p, nil
}

// SummaryApps returns the set in Redis order.
func (s *Store) SummaryApps(ctx context.Context, c apix.Call) ([]string, error) {
	if err := c.Err(); err != nil {
		return nil, err
	}
	ids, err := s.redis.SMembers(ctx, summaryKey)
	for _, id := range ids {
		if !utf8.ValidString(id) {
			return nil, errors.New("invalid summary app id encoding")
		}
	}
	return ids, err
}

// ChangeSummary returns the same decoded path ID for the Redis key member and the reply.
func (s *Store) ChangeSummary(ctx context.Context, c apix.Call, id string, add bool) (string, bool, error) {
	id = safehttp.ReplaceInvalidUTF8(id)
	if err := c.Err(); err != nil {
		return id, false, err
	}
	command := "SREM"
	if add {
		command = "SADD"
	}
	result, err := s.redis.Do(ctx, command, summaryKey, id)
	return id, result.Int > 0, err
}
