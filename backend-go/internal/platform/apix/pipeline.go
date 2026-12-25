package apix

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"maps"
	"net/http"
	"net/url"
	"runtime/debug"
	"slices"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// writeGrace is how long after the handler's deadline the connection may still be written,
// so the 504 itself can be sent.
const writeGrace = 10 * time.Second

// exchange is one request moving through the pipeline. It lives on the request goroutine.
type exchange struct {
	s            *Server
	m            *mounted
	w            http.ResponseWriter
	r            *http.Request
	requestID    string
	start        time.Time
	principal    Principal
	authed       bool
	gated        bool // the deletion gate read the tenant's marker and admitted it
	cancelStream context.CancelFunc

	status     int
	reason     Reason
	undeclared bool
	committed  bool
	stack      string
	// late is set when the response failed after its status was sent: a body write or a
	// stream that ended in error. QuietSuccess still logs such a request.
	late  bool
	names uploadNames
}

// serveAPI is the API handler: CORS first, because a preflight has no route, then the mux.
func (s *Server) serveAPI(w http.ResponseWriter, r *http.Request) {
	cors := rules.CORS(rules.CORSFacts{
		Options: r.Method == http.MethodOptions, Origin: r.Header.Get("Origin"),
		RequestMethod:  r.Header.Get("Access-Control-Request-Method"),
		RequestHeaders: r.Header.Get("Access-Control-Request-Headers"),
		Allowed:        s.cfg.CORSAllowedOrigins,
	})
	for name, value := range cors.Header {
		w.Header().Set(name, value)
	}
	if !cors.Preflight {
		// Starlette matches the decoded path. ServeMux otherwise treats an escaped
		// slash as part of one segment. Path is already decoded exactly once.
		if strings.Contains(r.URL.RawPath, "%2F") || strings.Contains(r.URL.RawPath, "%2f") {
			req := *r
			path := *r.URL
			path.RawPath = ""
			req.URL = &path
			r = &req
		}
		s.mux.ServeHTTP(w, r)
		return
	}
	start := s.clock.Now()
	reason := ReasonOK
	if cors.Status != http.StatusOK {
		reason = ReasonCORSRefused
	}
	w.Header().Set("Content-Type", "text/plain; charset=utf-8")
	w.WriteHeader(cors.Status)
	if _, err := io.WriteString(w, cors.Body); err != nil {
		reason = ReasonClientClosed
	}
	s.record(r.Context(), rules.LogFacts{
		RequestID: newRequestID(), Unit: unitNone, Route: routeUnmatched, Method: r.Method,
		Status: cors.Status, Reason: string(reason),
	}, start, reason == ReasonClientClosed)
}

// unmatched answers a request no route serves: 405 with Allow when the path exists under
// another method, else 404.
func (s *Server) unmatched(w http.ResponseWriter, r *http.Request) {
	start := s.clock.Now()
	var allowed []string
	for _, method := range rules.RouteMethods() {
		probe := r.Clone(r.Context())
		probe.Method = method
		if _, pattern := s.mux.Handler(probe); pattern != "" {
			// The standard mux also serves HEAD on a GET pattern. Starlette does not, so a
			// route counts only for the method it declared.
			if m := s.lookup(pattern); m != nil && m.route.Method == method {
				allowed = append(allowed, method)
			}
		}
	}
	response := rules.NoRoute()
	if len(allowed) > 0 {
		response = rules.MethodNotAllowed(allowed)
	}
	x := &exchange{s: s, w: w, r: r}
	x.write(fromRules(response))
	s.record(r.Context(), rules.LogFacts{
		RequestID: newRequestID(), Unit: unitNone, Route: routeUnmatched, Method: r.Method,
		Status: x.status, Reason: string(x.reason),
	}, start, x.late)
}

func (s *Server) lookup(pattern string) *mounted {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.routes[pattern]
}

// serveRoute runs one request through the fixed order.
func (s *Server) serveRoute(w http.ResponseWriter, r *http.Request, m *mounted) {
	if r.Method != m.route.Method {
		s.unmatched(w, r)
		return
	}
	x := &exchange{s: s, m: m, w: w, r: r, requestID: newRequestID(), start: s.clock.Now()}
	s.metrics.inflight.WithLabelValues(m.unit).Inc()
	// The request's own context is passed down explicitly: the handler's deadline and a
	// stream's bound are both derived from it, and the log line outlives it.
	request := r.Context()
	if scope := s.cfg.RequestScope; scope != nil {
		var done func(int)
		request, done = scope(request, m.route.Method, m.route.Pattern)
		defer func() { done(x.status) }()
	}
	defer x.finish(request)
	defer x.recovered(request)
	x.run(request)
}

func (x *exchange) run(request context.Context) {
	policy := x.m.route.Policy
	skew, refused := rules.ClockSkew(x.r.Header.Get("X-Request-Start-Time"), unixSeconds(x.start),
		x.s.cfg.MaximumAge.Seconds(), x.s.cfg.ClockSkewAllowance.Seconds())
	if refused {
		x.write(fromRules(skew))
		return
	}
	// The deadline is armed before anything that can wait, so it bounds the body read,
	// authentication, the gate, the fences and the limiter as well as the handler.
	split := x.s.cfg.MCPFallback != nil && x.m.unit == "mcp-hosted" && x.m.route.Method == http.MethodPost && (x.m.route.Pattern == "/v1/mcp" || x.m.route.Pattern == "/v1/mcp/sse")
	// The incumbent can spend 45s on one mutation. Preserve the 120s
	// request budget for fallback. Native reads have a shorter RPC deadline.
	ctx, cancel := context.WithTimeout(request, x.m.timeout)
	defer cancel()
	x.connectionDeadline(ctx, writeGrace)

	if policy.StreamUpload {
		x.upload(ctx)
		return
	}
	body, refusal := x.readBody(policy.MaxBodyBytes)
	x.names.source = &uploadSource{Reader: bytes.NewReader(body)}
	if refusal == nil && split {
		if handler := x.s.cfg.MCPFallback(body); handler != nil {
			// The incumbent owns admission, activity and rate charging for the
			// whole request. Never retry an admitted native call at this boundary.
			req := x.r.WithContext(ctx)
			req.Body = io.NopCloser(bytes.NewReader(body))
			req.GetBody = nil
			handler.ServeHTTP(proxyWriter{x.w, x}, req)
			return
		}
	}
	if refusal == nil && policy.JSONBody {
		refusal = checkJSON(x.r.Header.Get("Content-Type"), body)
	}
	if refusal == nil {
		refusal = x.admit(ctx, body)
	}
	if refusal != nil {
		x.write(x.orInterrupted(ctx, *refusal))
		return
	}
	if policy.Timeout == TimeoutStream {
		upstream, stop := context.WithCancel(request)
		defer stop()
		x.cancelStream = stop
		ctx = context.WithValue(ctx, streamContextKey{}, upstream)
	}
	x.handle(request, ctx, body)
}

// DetailQueryForwards reports whether a detail GET with this query may be handed to Python: the bare read, or one
// naming only the two filters both servers read alike, each at most once.
func DetailQueryForwards(raw string) bool {
	query, err := url.ParseQuery(raw)
	if err != nil {
		return false
	}
	for name, values := range query {
		if name != "include_discarded" && name != "source" || len(values) != 1 {
			return false
		}
	}
	return true
}

func (x *exchange) handle(request, ctx context.Context, body []byte) {
	in := x.input(body)
	in.CanForwardDetail = x.s.cfg.DetailFallback != nil && x.authed && x.gated && !x.m.records &&
		x.m.unit == "conversations" && x.m.route.Pattern == "/v1/conversations/{conversation_id}" &&
		x.r.Method == http.MethodGet && DetailQueryForwards(x.r.URL.RawQuery) && x.m.route.Policy.Effect == EffectPureRead
	out, err := x.m.route.Handle(ctx, x.requestCall(ctx), in)
	if in.CanForwardDetail && errors.Is(err, ErrForwardDetail) {
		if stopped := x.interrupted(ctx); stopped != nil {
			x.write(*stopped)
			return
		}
		// Stay inside the outer 30s LB budget, including admission and the snapshot.
		upstream, cancel := context.WithDeadline(ctx, x.start.Add(25*time.Second))
		defer cancel()
		x.s.cfg.DetailFallback.ServeHTTP(proxyWriter{x.w, x}, x.r.WithContext(upstream))
		return
	}
	if err != nil {
		x.write(x.classify(ctx, err))
		return
	}
	x.serve(request, out)
}

// readBody reads at most limit bytes. A longer body is a 413 before the handler runs.
func (x *exchange) readBody(limit int64) ([]byte, *reply) {
	if limit == BodyNone {
		return nil, nil
	}
	tooLarge := fromRules(rules.BodyTooLarge())
	if x.r.ContentLength > limit {
		return nil, &tooLarge
	}
	body, err := io.ReadAll(http.MaxBytesReader(x.w, x.r.Body, limit))
	if err == nil {
		return body, nil
	}
	if _, over := errors.AsType[*http.MaxBytesError](err); over {
		return nil, &tooLarge
	}
	unreadable := fromRules(rules.BodyUnreadable())
	return nil, &unreadable
}

// classify turns a handler's error into a reply.
func (x *exchange) classify(ctx context.Context, err error) reply {
	if interrupted := x.interrupted(ctx); interrupted != nil {
		return *interrupted
	}
	if refused, ok := errors.AsType[*Error](err); ok {
		return fromError(refused, x.m.reasons)
	}
	switch {
	case errors.Is(err, ErrAccountErased):
		return fromRules(rules.Erased())
	case errors.Is(err, docstore.ErrOwnerDeleting):
		return x.ownerDeleting(ctx)
	}
	return fromRules(rules.Internal(string(ReasonUnknown)))
}

// ownerDeleting answers a write the store refused because the owner is being deleted: the
// gate's own response for the marker as it reads now. If the marker cannot be read, or no
// longer blocks, the state is in flux and the answer is the retryable 503.
func (x *exchange) ownerDeleting(ctx context.Context) reply {
	if x.principal.Tenant == "" {
		return fromRules(rules.GateUnavailable())
	}
	marker, err := x.s.gate.Status(ctx, x.principal.Tenant)
	if err != nil {
		return fromRules(rules.GateUnavailable())
	}
	if decision := rules.Gate(marker.Exists, marker.Status); decision.Blocked {
		return fromRules(rules.GateRefused(decision))
	}
	return fromRules(rules.GateUnavailable())
}

// interrupted reports the reply for a request that can no longer be served normally: the
// shutdown grace ended, the deadline passed, or the client left. Nil means none of these.
func (x *exchange) interrupted(ctx context.Context) *reply {
	var r reply
	switch {
	case x.s.stopped.Load():
		r = fromRules(rules.ShuttingDown())
	case errors.Is(ctx.Err(), context.DeadlineExceeded):
		r = fromRules(rules.DeadlineExceeded())
	case ctx.Err() != nil:
		r = reply{status: statusClientClosed, reason: ReasonClientClosed, silent: true}
	default:
		return nil
	}
	return &r
}

func (x *exchange) orInterrupted(ctx context.Context, r reply) reply {
	if interrupted := x.interrupted(ctx); interrupted != nil {
		return *interrupted
	}
	return r
}

// serve writes a handler's output. A handler that succeeded is answered with its result
// even when the deadline passed while it ran: the work is done, and saying 504 would hide it.
func (x *exchange) serve(request context.Context, out Output) {
	status := out.Status
	if status == 0 {
		status = http.StatusOK
	}
	reason := ReasonOK
	if x.principal.Class == AuthAdminKeyUID {
		reason = ReasonAdminImpersonation
	}
	undeclared := false
	if out.Reason != "" && out.Reason != ReasonOK && reason != ReasonAdminImpersonation {
		reason = out.Reason
		if !x.m.reasons[reason] {
			reason, undeclared = ReasonUnknown, true
		}
	}
	if out.Raw == nil && (out.Stream != nil || out.StreamWithCall != nil) {
		x.undeclared = undeclared
		x.stream(request, out, status, reason)
		return
	}
	x.write(reply{status: status, reason: reason, body: out.Body, raw: out.Raw, header: out.Header, undeclared: undeclared})
}

// input is the handler's view: the body, and only the headers its Policy lists.
func (x *exchange) input(body []byte) Input {
	var query url.Values
	var queryErr error
	params := func() url.Values {
		if query == nil {
			query, queryErr = url.ParseQuery(x.r.URL.RawQuery)
		}
		return query
	}
	return Input{
		Path:  x.r.PathValue,
		Query: func(name string) []string { return params()[name] },
		QueryNames: func() ([]string, error) {
			return slices.Collect(maps.Keys(params())), queryErr
		},
		Header: func(name string) string {
			if !x.m.headers[http.CanonicalHeaderKey(name)] {
				return ""
			}
			return x.r.Header.Get(name)
		},
		HeaderValues: func(name string) []string {
			if !x.m.headers[http.CanonicalHeaderKey(name)] {
				return nil
			}
			return slices.Clone(x.r.Header.Values(name))
		},
		Body:     body,
		Uploaded: func(names []string) { x.names.files, x.names.known = names, true },
	}
}

// connectionDeadline bounds reads and writes on the connection by the context's deadline
// plus a grace for the response. A transport without deadlines (a test recorder) has none.
func (x *exchange) connectionDeadline(ctx context.Context, grace time.Duration) {
	deadline, ok := ctx.Deadline()
	if !ok {
		return
	}
	controller := http.NewResponseController(x.w)
	err := errors.Join(controller.SetReadDeadline(deadline), controller.SetWriteDeadline(deadline.Add(grace)))
	if err != nil && !errors.Is(err, http.ErrNotSupported) {
		x.s.log.LogAttrs(ctx, slog.LevelWarn, "could not set a connection deadline", slog.String("request_id", x.requestID))
	}
}

// recovered turns a handler panic into a 500. The stack is logged once, in the request
// line; the panic value is not, because it can quote request data.
func (x *exchange) recovered(request context.Context) {
	if recover() == nil {
		return
	}
	x.stack = string(debug.Stack())
	if !x.committed {
		x.write(fromRules(rules.Internal(string(ReasonPanic))))
		return
	}
	// The response had started (a stream). There is no way to change it: drop the
	// connection so the client sees a broken response, not a complete one.
	x.reason = ReasonPanic
	conn, _, err := http.NewResponseController(x.w).Hijack()
	if err != nil {
		return
	}
	if err := conn.Close(); err != nil {
		x.s.log.LogAttrs(context.WithoutCancel(request), slog.LevelWarn, "could not close a connection after a panic",
			slog.String("request_id", x.requestID))
	}
}

// finish makes the one metric observation and the one log line.
func (x *exchange) finish(ctx context.Context) {
	x.s.metrics.inflight.WithLabelValues(x.m.unit).Dec()
	facts := rules.LogFacts{
		RequestID: x.requestID, Unit: x.m.unit, Route: x.m.route.Pattern, Method: x.m.route.Method,
		Status: x.status, Reason: string(x.reason), Undeclared: x.undeclared, Stack: x.stack,
	}
	if x.authed {
		facts.Auth = x.principal.Class.String()
		facts.TenantHash = x.s.tenantHash(x.principal.Tenant)
	}
	x.s.record(ctx, facts, x.start, x.late)
}

// record observes one finished request and writes its line. late marks a response that
// failed after its status was sent, which QuietSuccess must still log.
func (s *Server) record(ctx context.Context, facts rules.LogFacts, start time.Time, late bool) {
	elapsed := s.clock.Now().Sub(start)
	facts.DurationMillis = elapsed.Milliseconds()
	s.metrics.observe(facts.Unit, facts.Route, facts.Method, facts.Status, Reason(facts.Reason), elapsed.Seconds())
	if s.cfg.QuietSuccess && !late && facts.Status < http.StatusBadRequest && facts.Stack == "" && !facts.Undeclared {
		return
	}
	level := slog.LevelInfo
	if facts.Status >= http.StatusInternalServerError {
		level = slog.LevelError
	}
	fields := rules.LogFields(facts)
	attrs := make([]slog.Attr, len(fields))
	for i, field := range fields {
		attrs[i] = slog.Any(field.Key, field.Value)
	}
	// The line is written even when the request's context has ended.
	s.log.LogAttrs(context.WithoutCancel(ctx), level, "request", attrs...)
}

// tenantHash is the salted hash that stands for a tenant in logs: stable for one salt, so
// one tenant's lines can be correlated, and not reversible to the uid.
func (s *Server) tenantHash(tenant string) string {
	if tenant == "" {
		return ""
	}
	mac := hmac.New(sha256.New, s.cfg.LogSalt)
	mac.Write([]byte(tenant))
	return hex.EncodeToString(mac.Sum(nil))[:16]
}

func newRequestID() string {
	var raw [16]byte
	// crypto/rand.Read does not fail on supported platforms; it aborts the process instead.
	if _, err := rand.Read(raw[:]); err != nil {
		return "unavailable"
	}
	return hex.EncodeToString(raw[:])
}

// FastAPI parses nonempty JSON before solve_dependencies. Missing bodies,
// other media types and schema errors are validated after admission.
func checkJSON(contentType string, body []byte) *reply {
	if len(body) == 0 {
		return nil
	}
	if contentType != "" {
		media, _, _ := strings.Cut(contentType, ";")
		main, sub, _ := strings.Cut(strings.ToLower(strings.TrimSpace(media)), "/")
		if main != "application" || (sub != "json" && !strings.HasSuffix(sub, "+json")) {
			return nil
		}
	}
	// Starlette passes bytes to json.loads, which strips a leading UTF-8 BOM.
	body = bytes.TrimPrefix(body, []byte{0xef, 0xbb, 0xbf})
	if !utf8.Valid(body) {
		r := fromError(&Error{Status: 400, Reason: ReasonBadJSON, Detail: "There was an error parsing the body"}, nil)
		return &r
	}
	if json.Valid(body) {
		return nil
	}
	// FastAPI answers with Python's decoder message and character position.
	if msg, pos, ok := pyDecodeError([]rune(string(body))); ok {
		r := fromError(&Error{Status: 422, Reason: ReasonBadJSON, Detail: []issueWire{{
			Type: "json_invalid", Loc: []any{"body", pos}, Msg: "JSON decode error", Input: struct{}{},
			Context: map[string]any{"error": msg},
		}}}, nil)
		return &r
	}
	// NaN and Infinity decode in Python and not in Go. FastAPI uses zero-based character positions. Go counts bytes through
	// the offending byte, except at EOF where the position is already past it.
	var raw json.RawMessage
	err := json.Unmarshal(body, &raw)
	offset := int64(len(body))
	if syntax, ok := errors.AsType[*json.SyntaxError](err); ok && syntax.Error() != "unexpected end of JSON input" {
		offset = syntax.Offset - 1
	}
	r := fromError(BadJSON(int64(utf8.RuneCount(body[:offset]))), nil)
	return &r
}
