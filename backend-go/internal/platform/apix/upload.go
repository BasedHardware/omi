package apix

import (
	"context"
	"io"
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

func (x *exchange) upload(ctx context.Context) {
	select {
	case x.m.uploads <- struct{}{}:
		defer func() { <-x.m.uploads }()
	default:
		x.write(reply{status: 503, reason: ReasonUnknown})
		return
	}
	// Spend the 30 s LB budget from the start, reserving two seconds for
	// the response. Neither transfer nor fallback inherits this local timer.
	local, cancel := context.WithTimeout(ctx, 28*time.Second)
	defer cancel()
	if refusal := x.admit(local, nil); refusal != nil {
		x.write(x.orInterrupted(local, *refusal))
		return
	}
	in := x.input(nil)
	in.Length = x.r.ContentLength
	in.Upload = http.MaxBytesReader(x.w, x.r.Body, x.m.route.Policy.MaxBodyBytes)
	proxy := x.s.cfg.UploadProxy
	var original UploadScratch
	if proxy != nil {
		if !proxy.Candidate(x.r) {
			x.forwardUpload(ctx, x.r.Body)
			return
		}
		f, err := proxy.Scratch()
		if err != nil {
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
