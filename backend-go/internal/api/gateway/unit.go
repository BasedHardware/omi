package gateway

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// The route patterns.
const (
	RouteHealth     = "/health"
	RouteReady      = "/ready"
	RouteEmbeddings = "/v1/embeddings"
	RouteChat       = "/v1/chat/completions"
	RouteOperations = "/v1/chat/completions/operations"
	RouteOperation  = "/v1/chat/completions/operations/{key}"
)

// The request body bounds. Python has none on the ordinary routes; these are the shell's
// backstop. The keyed route's bound sits above the protocol's own one-mebibyte rule, so the
// protocol's 413 is the answer a client sees.
const (
	maxChatBody       int64 = 32 << 20
	maxEmbeddingsBody int64 = 8 << 20
	maxKeyedBody      int64 = 2 << 20
)

// Body is a finished JSON response body. It is written byte for byte: the bytes are the
// contract (a keyed replay returns exactly what was stored).
type Body []byte

// MarshalJSON returns the body unchanged.
func (b Body) MarshalJSON() ([]byte, error) { return b, nil }

type unit struct {
	cfg   Config
	ports Ports
}

// New builds the gateway unit.
func New(cfg Config, ports Ports) apix.Unit {
	u := &unit{cfg: cfg, ports: ports}
	return apix.Unit{
		Name:    "gateway",
		Reasons: Reasons(),
		Routes: []apix.Route{
			{Method: "GET", Pattern: RouteHealth, Policy: healthPolicy(), Handle: u.health},
			u.service("GET", RouteReady, apix.BodyNone, apix.TimeoutDefault, u.ready),
			u.service("POST", RouteEmbeddings, maxEmbeddingsBody, apix.TimeoutDefault, u.embeddings),
			u.service("POST", RouteChat, maxChatBody, apix.TimeoutStream, u.chat),
			u.service("POST", RouteOperations, maxKeyedBody, apix.TimeoutStream, u.keyedChat),
			u.service("GET", RouteOperation, apix.BodyNone, apix.TimeoutDefault, u.keyedLookup),
		},
	}
}

func healthPolicy() apix.Policy {
	return apix.Policy{
		Auth: []apix.AuthClass{apix.AuthNone}, Deletion: apix.GateNone, RateLimit: apix.NoRateLimit(),
		Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone, Surface: apix.SurfaceMonitoring,
		DataDomain: apix.DomainMetrics,
	}
}

// service is a route behind service authentication. The deletion gate is none at the
// shell: the caller is a service, and every write this unit makes is fenced by the asserted
// owner's deletion marker inside its own transaction.
func (u *unit) service(method, pattern string, maxBody int64, timeout apix.TimeoutClass, handle apix.HandlerFunc) apix.Route {
	return apix.Route{
		Method: method, Pattern: pattern, Handle: handle, Verify: u.verify,
		Policy: apix.Policy{
			Auth: []apix.AuthClass{apix.AuthSignedToken}, Deletion: apix.GateNone, RateLimit: apix.NoRateLimit(),
			Timeout: timeout, MaxBodyBytes: maxBody, Surface: apix.SurfaceInternalControlPlane,
			DataDomain: apix.DomainChat, Headers: readHeaders(),
		},
	}
}

func (u *unit) health(context.Context, apix.Call, apix.Input) (apix.Output, error) {
	return apix.Output{Status: 200, Body: Body(`{"status":"healthy"}`)}, nil
}

// ready reports the loaded configuration, or 503 when a managed provider that serves a lane
// has no key: a gateway that can only answer with a provider failure is not ready.
func (u *unit) ready(_ context.Context, _ apix.Call, in apix.Input) (apix.Output, error) {
	if refused := denied(second(u.admit(in))); refused != nil {
		return apix.Output{}, refused
	}
	state := u.ports.Resolver.Ready()
	if state.MissingCredential != "" {
		u.ports.Observer.Outcome(RouteReady, ReasonNotReady)
		return apix.Output{}, &apix.Error{Status: 503, Reason: ReasonNotReady, Detail: state.MissingCredential}
	}
	lanes := make([]rules.Value, 0, len(state.Lanes))
	for _, lane := range state.Lanes {
		lanes = append(lanes, rules.String(lane))
	}
	body := object(
		"status", rules.String("ready"),
		"lanes", rules.Value{Kind: rules.KindArray, Arr: lanes},
		"route_artifact_count", rules.Int(int64(state.RouteArtifactCount)),
		"managed_messages_provider", rules.String(orNone(state.MessagesProvider)),
		"managed_chat_provider", rules.String(orNone(state.ChatProvider)),
		"managed_web_search_provider", rules.String(orNone(state.WebSearchProvider)),
	)
	return u.reply(RouteReady, apix.ReasonOK, 200, body, nil)
}

// reply renders a JSON value the way Starlette does and counts the outcome.
func (u *unit) reply(route string, reason apix.Reason, status int, body rules.Value, headers map[string]string) (apix.Output, error) {
	raw, err := rules.Encode(body, rules.Format{})
	if err != nil {
		return apix.Output{}, err
	}
	u.ports.Observer.Outcome(route, reason)
	return apix.Output{Status: status, Body: Body(raw), Header: headers}, nil
}

// refuse renders a gateway error.
func (u *unit) refuse(route string, failure rules.Failure, headers map[string]string) (apix.Output, error) {
	return u.reply(route, failureReason(failure), rules.Status(failure), rules.ErrorBody(failure), headers)
}

// keyedRefuse renders a keyed-protocol error. It is never cached.
func (u *unit) keyedRefuse(route string, code rules.ProtocolCode) (apix.Output, error) {
	status, retryAfter := rules.KeyedStatus(code)
	headers := map[string]string{"Cache-Control": "no-store"}
	if retryAfter != "" {
		headers["Retry-After"] = retryAfter
	}
	return u.reply(route, keyedReason(code), status, rules.KeyedErrorBody(code), headers)
}

func object(pairs ...any) rules.Value {
	out := rules.Value{Kind: rules.KindObject}
	for i := 0; i+1 < len(pairs); i += 2 {
		key, _ := pairs[i].(string)
		val, _ := pairs[i+1].(rules.Value)
		out.Obj = append(out.Obj, rules.Member{Key: key, Val: val})
	}
	return out
}

func orNone(s string) string {
	if s == "" {
		return "none"
	}
	return s
}

func second[A, B any](_ A, b B) B { return b }
