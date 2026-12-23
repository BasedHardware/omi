package apix

import (
	"context"
	"errors"
	"io"
	"maps"
	"net/http"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

// UploadScratch is an unlinked file for replaying one bounded upload.
type UploadScratch interface {
	io.WriteCloser
	io.ReaderAt
	io.Seeker
}

// UploadProxy is bound by the binary to one incumbent. The request cannot
// choose the destination. Only the shell sees credentials and the raw wire.
type UploadProxy struct {
	Candidate func(*http.Request) bool
	Scratch   func() (UploadScratch, error)
	Handler   http.Handler
}

// uploadBudget is the 30 s LB budget, reserving two seconds for the response.
const uploadBudget = 28 * time.Second

// uploadNames is what a refusal can learn about the uploaded files: the names a handler
// reported, or the body they can still be read from. source is nil once the body is gone.
type uploadNames struct {
	files  []string
	known  bool
	source *uploadSource
}

// uploadSource remembers whether anything was read, because a refusal can only find file
// names in a body it reads from the start.
type uploadSource struct {
	io.Reader
	consumed bool
	// socket marks the client's connection, whose reads can stall.
	socket bool
}

func (s *uploadSource) Read(p []byte) (int, error) {
	s.consumed = true
	return s.Reader.Read(p)
}

// refused applies the route's final form to r's headers and returns the replacement body.
func (x *exchange) refused(r *reply, payload []byte) any {
	refusal := Refusal{Reason: r.reason, Body: payload, Header: maps.Clone(r.header),
		Request: x.input(nil).Header, Files: x.names.files, Named: x.names.known}
	if !x.names.known && x.names.source != nil && !x.names.source.consumed && !x.s.stopped.Load() {
		refusal.Upload = x.names.source
		if x.names.source.socket {
			// Bound the read alone: the refusal must still be written after a stalled body.
			left := uploadBudget - x.s.clock.Now().Sub(x.start)
			ctx, cancel := context.WithTimeout(x.r.Context(), max(left, 0))
			defer cancel()
			if end, ok := ctx.Deadline(); ok {
				if err := http.NewResponseController(x.w).SetReadDeadline(end); err != nil && !errors.Is(err, http.ErrNotSupported) {
					refusal.Upload = nil
				}
			}
		}
	}
	var body any
	r.header, body = x.m.route.Refused(refusal)
	return body
}

// UploadUnreachable is the UploadProxy's error handler: the hop produced no response, so
// the refusal is the shell's own.
func UploadUnreachable(w http.ResponseWriter, _ *http.Request, _ error) {
	if p, ok := w.(proxyWriter); ok {
		p.x.write(reply{status: http.StatusServiceUnavailable, reason: ReasonUnknown})
		return
	}
	w.WriteHeader(http.StatusServiceUnavailable)
}

func (x *exchange) upload(ctx context.Context) {
	x.names.source = &uploadSource{Reader: http.MaxBytesReader(x.w, x.r.Body, x.m.route.Policy.MaxBodyBytes), socket: true}
	select {
	case x.m.uploads <- struct{}{}:
		defer func() { <-x.m.uploads }()
	default:
		x.write(reply{status: 503, reason: ReasonUnknown})
		return
	}
	// Spend the LB budget from the start. Neither transfer nor fallback inherits this
	// local timer.
	local, cancel := context.WithTimeout(ctx, uploadBudget)
	defer cancel()
	if refusal := x.admit(local, nil); refusal != nil {
		x.write(x.orInterrupted(local, *refusal))
		return
	}
	in := x.input(nil)
	in.Length = x.r.ContentLength
	in.Upload = x.names.source
	proxy := x.s.cfg.UploadProxy
	var original UploadScratch
	if proxy != nil {
		if !proxy.Candidate(x.r) {
			x.names.source = nil // The transport owns the body from here.
			x.forwardUpload(ctx, x.r.Body)
			return
		}
		f, err := proxy.Scratch()
		if err != nil {
			x.names.source = nil // The transport owns the body from here.
			x.forwardUpload(ctx, x.r.Body)
			return
		}
		defer func() {
			if closeErr := f.Close(); closeErr != nil {
				x.reason = ReasonUnknown
			}
		}()
		original = f
		in.Upload = io.TeeReader(in.Upload, f)
	}
	// Context cancellation alone cannot interrupt a blocked multipart read.
	// Keep the shorter socket deadline through any unread scratch suffix.
	x.connectionDeadline(local, writeGrace)
	out, err := x.m.route.Handle(local, x.requestCall(local), in)
	if err != nil {
		x.write(x.classify(local, err))
		return
	}
	if !out.ForwardUpload {
		x.serve(local, out)
		return
	}
	if original == nil || ctx.Err() != nil {
		x.write(x.orInterrupted(ctx, fromRules(rules.Internal(string(ReasonUnknown)))))
		return
	}
	// Include multipart read-ahead and any unread suffix. A scratch write
	// failure must never cause a truncated retry.
	if _, err = io.Copy(io.Discard, in.Upload); err != nil {
		x.write(fromRules(rules.BodyUnreadable()))
		return
	}
	n, err := original.Seek(0, io.SeekCurrent)
	if err != nil || n != in.Length {
		x.write(fromRules(rules.BodyUnreadable()))
		return
	}
	x.connectionDeadline(ctx, writeGrace)
	x.names.source = &uploadSource{Reader: io.NewSectionReader(original, 0, n)}
	x.forwardUpload(ctx, io.NopCloser(io.NewSectionReader(original, 0, n)))
}

type proxyWriter struct {
	http.ResponseWriter
	x *exchange
}

// Unwrap lets ReverseProxy flush SSE frames through ResponseController.
func (w proxyWriter) Unwrap() http.ResponseWriter { return w.ResponseWriter }

func (w proxyWriter) WriteHeader(code int) {
	if code < 200 {
		w.ResponseWriter.WriteHeader(code)
		return
	}
	w.x.status, w.x.committed, w.x.reason = code, true, ReasonOK
	w.ResponseWriter.WriteHeader(code)
}

func (x *exchange) forwardUpload(ctx context.Context, body io.ReadCloser) {
	req := x.r.WithContext(ctx)
	req.Body = body
	x.s.cfg.UploadProxy.Handler.ServeHTTP(proxyWriter{x.w, x}, req)
}
