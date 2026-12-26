package apix

import (
	"bytes"
	"encoding/json"
	"errors"
	"net/http"
	"slices"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

// statusClientClosed is the status recorded, never sent, for a request whose client left.
const statusClientClosed = 499

// reply is one response as the pipeline writes and records it.
type reply struct {
	status int
	reason Reason
	// body is marshalled as JSON; nil sends no body.
	body   any
	raw    []byte
	header map[string]string
	// silent records the outcome without writing: there is nobody to write to.
	silent bool
	// undeclared marks a reason the unit emitted without declaring it.
	undeclared bool
}

func fromRules(r rules.Response) reply {
	return reply{status: r.Status, reason: Reason(r.Reason), body: r.Body(), header: r.Header}
}

// errorFrom turns a rules response into the *Error an Authenticator returns.
func errorFrom(r rules.Response) *Error {
	return &Error{Status: r.Status, Reason: Reason(r.Reason), Detail: r.Detail, Header: r.Header}
}

// fromError turns a handler's or an authenticator's *Error into a reply. declared is the
// set of reasons the caller may emit besides the shell's; any other reason is served with
// its status and counted as unknown.
func fromError(e *Error, declared map[Reason]bool) reply {
	r := reply{status: e.Status, reason: e.Reason, body: map[string]any{"detail": e.Detail}, raw: e.Raw, header: e.Header}
	if r.status < 400 || r.status > 599 {
		return fromRules(rules.Internal(string(ReasonUnknown)))
	}
	if !declared[e.Reason] && !shellReason(e.Reason) {
		r.reason, r.undeclared = ReasonUnknown, true
	}
	return r
}

func shellReason(reason Reason) bool { return slices.Contains(ShellReasons(), reason) }

// encode marshals a body the way Starlette's JSONResponse does where it matters to a
// client: compact, and without escaping <, > and &.
func encode(body any) ([]byte, error) {
	var buf bytes.Buffer
	encoder := json.NewEncoder(&buf)
	encoder.SetEscapeHTML(false)
	if err := encoder.Encode(body); err != nil {
		return nil, errors.New("apix: the response body does not marshal")
	}
	return bytes.TrimSuffix(buf.Bytes(), []byte("\n")), nil
}

// write sends a reply and records it on the exchange. A body that does not marshal is a
// 500 with reason unknown: the handler returned something that is not a wire value.
func (x *exchange) write(r reply) {
	if r.silent {
		x.status, x.reason, x.undeclared = r.status, r.reason, r.undeclared
		return
	}
	payload := r.raw
	if r.raw == nil && r.body != nil {
		encoded, err := encode(r.body)
		if err != nil {
			x.write(fromRules(rules.Internal(string(ReasonUnknown))))
			return
		}
		payload = encoded
	}
	if r.status == http.StatusServiceUnavailable && x.m != nil && x.m.route.Refused != nil {
		if body := x.refused(&r, payload); body != nil {
			encoded, err := encode(body)
			if err != nil {
				x.write(fromRules(rules.Internal(string(ReasonUnknown))))
				return
			}
			payload, r.raw, r.body = encoded, nil, body
		}
	}
	header := x.w.Header()
	for name, value := range r.header {
		header.Set(name, value)
	}
	if r.raw != nil {
		header.Set("Content-Length", strconv.Itoa(len(payload)))
	} else if r.body != nil {
		header.Set("Content-Type", "application/json")
	}
	x.status, x.reason, x.undeclared, x.committed = r.status, r.reason, r.undeclared, true
	x.w.WriteHeader(r.status)
	if len(payload) == 0 || x.r.Method == http.MethodHead {
		return
	}
	if _, err := x.w.Write(payload); err != nil {
		// The client left between the header and the body. The outcome was already decided.
		x.reason, x.late = ReasonClientClosed, true
	}
}
