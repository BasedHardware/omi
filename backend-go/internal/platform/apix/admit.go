package apix

import (
	"context"
	"maps"
	"net/http"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

// admit authenticates, checks the account-deletion gate and fences, then spends a rate slot before optional activity.
func (x *exchange) admit(ctx context.Context, body []byte) *reply {
	if refusal := x.authenticate(ctx, body); refusal != nil {
		return refusal
	}
	if refusal := x.gate(ctx); refusal != nil {
		return refusal
	}
	if refusal := x.checkFences(ctx); refusal != nil {
		return refusal
	}
	if x.m.records && x.gated && (x.principal.Class == AuthFirebaseUser || x.principal.Class == AuthAdminKeyUID) {
		// Python's get_current_user_uid records here, before with_rate_limit counts.
		if stopped := x.recordActivity(ctx); stopped != nil {
			return stopped
		}
	}
	if refusal := x.limit(ctx); refusal != nil {
		return refusal
	}
	if x.m.route.Policy.AuthActivity == AuthWithActivityHooks {
		return x.recordActivity(ctx)
	}
	return nil
}

// recordActivity runs the server's activity hook; it can only stop a request that is
// already interrupted.
func (x *exchange) recordActivity(ctx context.Context) *reply {
	if stopped := x.interrupted(ctx); stopped != nil {
		return stopped
	}
	x.s.cfg.ActivityHook(ctx, Activity{
		Tenant: x.principal.Tenant, Method: x.r.Method, Pattern: x.m.route.Pattern,
		AppPlatform:  x.r.Header.Get("X-App-Platform"),
		DeviceIDHash: x.r.Header.Get("X-Device-Id-Hash"),
		AppVersion:   x.r.Header.Get("X-App-Version"),
	})
	return x.interrupted(ctx)
}

// authenticate tries the route's mechanisms in order. The first that accepts wins; when
// none does, the first mechanism's refusal is the response.
func (x *exchange) authenticate(ctx context.Context, body []byte) *reply {
	in := x.authInput()
	var first *reply
	for _, class := range x.m.route.Policy.Auth {
		principal, refused := x.verify(ctx, class, in, body)
		if refused == nil {
			principal.Class = class
			if class.Kind() == KindTenant && principal.Tenant == "" {
				// A user mechanism that accepted without naming the user is a broken
				// authenticator. Refuse rather than serve a request with no owner.
				broken := fromRules(rules.Internal(string(ReasonUnknown)))
				return &broken
			}
			x.principal, x.authed = principal, true
			return nil
		}
		if first == nil {
			var declared map[Reason]bool
			if class == AuthSignedToken {
				declared = x.m.reasons
			}
			r := fromError(refused, declared)
			first = &r
		}
	}
	return first
}

func (x *exchange) verify(ctx context.Context, class AuthClass, in Input, body []byte) (Principal, *Error) {
	switch class {
	case AuthNone:
		return Principal{}, nil
	case AuthSignedToken:
		in.Body = body
		return x.m.route.Verify(in, x.start)
	case AuthAdminKey:
		if validate := x.m.route.ValidateSecretKeyRequest; validate != nil {
			check := in
			check.Body = body
			if problem := validate(check); problem != nil {
				return Principal{}, problem
			}
			header := in.Header
			in.Header = func(name string) string {
				if http.CanonicalHeaderKey(name) == "X-Admin-Key" {
					return ""
				}
				return header(name)
			}
		}
		return x.s.auth[class].Authenticate(ctx, class, in)
	case AuthFirebaseUser:
		principal, refused := x.s.auth[class].Authenticate(ctx, class, in)
		if refused != nil && refused.Status == http.StatusUnauthorized {
			if mismatch, ok := rules.FirebaseKeyMismatch(in.Header("Authorization")); ok {
				return Principal{}, errorFrom(mismatch)
			}
		}
		return principal, refused
	case AuthAdminKeyUID, AuthDevAPIKey, AuthMCPKey, AuthMCPOAuth,
		AuthInternalOIDC, AuthSupportCaller:
		return x.s.auth[class].Authenticate(ctx, class, in)
	}
	return Principal{}, errorFrom(rules.Internal(string(ReasonUnknown)))
}

// authInput is the view for authenticators and fences: every header and no body.
func (x *exchange) authInput() Input {
	return Input{
		Path:         x.r.PathValue,
		Query:        func(name string) []string { return x.r.URL.Query()[name] },
		Header:       x.r.Header.Get,
		HeaderNames:  func() []string { return slices.Collect(maps.Keys(x.r.Header)) },
		HeaderValues: func(name string) []string { return slices.Clone(x.r.Header.Values(name)) },
		Method:       x.r.Method,
		URLPath:      x.r.URL.Path,
		RemoteAddr:   x.r.RemoteAddr,
		ClientIP:     rules.ClientAddress(x.r.RemoteAddr, x.r.Header.Values("X-Forwarded-For"), x.s.cfg.TrustedProxyHops),
	}
}

// gate refuses a tenant whose deletion marker blocks access. An unreadable marker refuses
// too: it is never read as "no deletion".
func (x *exchange) gate(ctx context.Context) *reply {
	if x.principal.Tenant == "" || x.m.route.Policy.Deletion != GateEnforced {
		return nil
	}
	marker, err := x.s.gate.Status(ctx, x.principal.Tenant)
	if err != nil {
		unavailable := fromRules(rules.GateUnavailable())
		return &unavailable
	}
	decision := rules.Gate(marker.Exists, marker.Status)
	if !decision.Blocked {
		x.gated = true
		return nil
	}
	refused := fromRules(rules.GateRefused(decision))
	return &refused
}

func (x *exchange) checkFences(ctx context.Context) *reply {
	if len(x.m.fences) == 0 {
		return nil
	}
	in := x.authInput()
	for _, admit := range x.m.fences {
		p := x.principal
		// Keep the original scopes available to detect an in-place change.
		p.Scopes = slices.Clone(p.Scopes)
		p.Keys = slices.Clone(p.Keys)
		next, refused := admit(ctx, p, in)
		if refused != nil {
			r := fromError(refused, x.m.reasons)
			return &r
		}
		if !x.principal.sameIdentity(next) {
			broken := fromRules(rules.Internal(string(ReasonUnknown)))
			return &broken
		}
		x.principal.Keys = next.Keys
	}
	return nil
}

// limit spends one slot of the route's rate policy.
func (x *exchange) limit(ctx context.Context) *reply {
	limit := x.m.route.Policy.RateLimit
	if limit.Name == rules.NoLimitName || limit.Subject == SubjectCustom || (limit.Subject == SubjectUID && limit.InHandler) {
		return nil
	}
	key := x.limitKey(limit.Subject)
	if subject := x.m.route.APIKeySubject; limit.Subject == SubjectAPIKey && subject != nil {
		var refusal *Error
		key, refusal = subject(ctx, x.requestCall(ctx), x.authInput())
		if refusal != nil {
			denied := fromError(refusal, x.m.reasons)
			return &denied
		}
	}
	if key == "" {
		missing := fromRules(rules.SubjectMissing(string(limit.Subject)))
		return &missing
	}
	count, err := x.s.limits.Take(ctx, limit, key)
	if err != nil {
		if limit.Outage == OutageAllow {
			x.s.metrics.fallback.WithLabelValues(x.m.unit, fallbackOutage).Inc()
			return nil
		}
		unavailable := fromRules(rules.LimiterUnavailable())
		return &unavailable
	}
	decision := rules.Decide(count.Current, count.TTLSeconds, count.Max)
	if decision.Allowed {
		return nil
	}
	if count.Shadow {
		x.s.metrics.fallback.WithLabelValues(x.m.unit, fallbackShadow).Inc()
		return nil
	}
	limited := fromRules(rules.RateLimited(decision.RetryAfter, count.Max))
	return &limited
}

func (x *exchange) limitKey(subject RateSubject) string {
	switch subject {
	case SubjectUID:
		return x.principal.Tenant
	case SubjectAPIKey, SubjectAppKey:
		return x.principal.RateKey
	case SubjectIP:
		return rules.ClientAddress(x.r.RemoteAddr, x.r.Header.Values("X-Forwarded-For"), x.s.cfg.TrustedProxyHops)
	case SubjectCustom, SubjectNone:
	}
	return ""
}

type streamContextKey struct{}

// StreamContext is the lifetime of an upstream opened before committing headers.
// The opener must still honor the handler context until the first event arrives.
func StreamContext(ctx context.Context) context.Context {
	if stream, ok := ctx.Value(streamContextKey{}).(context.Context); ok {
		return stream
	}
	return ctx
}

// stream writes a streamed response. Its headers go out first; from then on the status
// cannot change, so a failure is recorded in the reason alone.
func (x *exchange) stream(request context.Context, out Output, status int, reason Reason) {
	header := x.w.Header()
	for name, value := range out.Header {
		header.Set(name, value)
	}
	x.status, x.reason, x.committed = status, reason, true
	x.w.WriteHeader(status)

	ctx, cancel := context.WithTimeout(request, x.s.cfg.StreamMax)
	defer cancel()
	if x.cancelStream != nil {
		stop := context.AfterFunc(ctx, x.cancelStream)
		defer stop()
	}
	x.connectionDeadline(ctx, 0)
	controller := http.NewResponseController(x.w)
	writer := streamWriter{w: x.w, flush: controller.Flush}
	var err error
	if out.StreamWithCall != nil {
		call := x.requestCall(ctx)
		err = out.StreamWithCall(ctx, call, writer)
	} else {
		err = out.Stream(ctx, writer)
	}
	if err == nil {
		return
	}
	ended := x.classify(ctx, err)
	x.reason, x.undeclared, x.late = ended.reason, ended.undeclared, true
}

type streamWriter struct {
	w     http.ResponseWriter
	flush func() error
}

func (s streamWriter) Write(p []byte) (int, error) { return s.w.Write(p) }
func (s streamWriter) Flush() error                { return s.flush() }
