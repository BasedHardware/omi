package main

import (
	"bytes"
	"context"
	"errors"
	"io"
	"mime/multipart"
	"net/http"
	"net/http/httputil"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const capturePath = "/v2/capture-receipts/upload"

type captureKey struct{}
type captureBody struct {
	body        bytes.Buffer
	contentType string
}

func captureScope(next func(context.Context, string, string) (context.Context, func(int))) func(context.Context, string, string) (context.Context, func(int)) {
	return func(ctx context.Context, method, pattern string) (context.Context, func(int)) {
		ctx, done := next(ctx, method, pattern)
		if pattern == capturePath {
			ctx = context.WithValue(ctx, captureKey{}, new(captureBody))
		}
		return ctx, done
	}
}

func submitCapture(ctx context.Context, c apix.Call, name string, data []byte) error {
	if err := c.Err(); err != nil {
		return err
	}
	dst, ok := ctx.Value(captureKey{}).(*captureBody)
	if !ok {
		return errors.New("missing capture request scope")
	}
	writer := multipart.NewWriter(&dst.body)
	file, err := writer.CreateFormFile("files", name)
	if err != nil {
		return err
	}
	if _, err = file.Write(data); err != nil {
		return err
	}
	if err = writer.Close(); err != nil {
		return err
	}
	dst.contentType = writer.FormDataContentType()
	return nil
}

func syncCandidate(r *http.Request) bool {
	if r.Method == http.MethodGet {
		return r.ContentLength == 0
	}
	if r.URL.Path != capturePath {
		return ordinaryCandidate(r)
	}
	// record_wal_rollover.strict_s1 and record_wal_unsigned.candidate
	// require the sparse path when they check the shared receipt.
	if len(r.Header.Values("X-Omi-Capture-Evidence")) != 0 || r.URL.Query().Has("recording_session_id") && len(r.Header.Values("X-Omi-Sync-Capture-Manifest")) == 0 && len(r.Header.Values("X-Omi-Wal-Retry")) == 0 {
		return false
	}
	return r.ContentLength > 0 && r.ContentLength <= 9<<20 && len(r.Header.Values("Content-Type")) == 1 && r.Header.Get("Content-Encoding") == "" && len(r.Header.Values("X-Omi-Shared-Receipt")) == 1
}

// Unprocessed uploads must reach Python's sparse route. Only a verified
// reconstruction may enter the common multipart intake directly.
func rewriteCapture(p *httputil.ProxyRequest) {
	dst, ok := p.In.Context().Value(captureKey{}).(*captureBody)
	if !ok && p.In.URL.Path != capturePath {
		return
	}
	if !ok || dst.contentType == "" {
		p.Out.URL.Path = capturePath
		return
	}
	p.Out.Body = io.NopCloser(&dst.body)
	p.Out.ContentLength = int64(dst.body.Len())
	p.Out.TransferEncoding = nil
	for _, h := range []string{"Content-Length", "Content-Encoding", "Content-MD5", "Digest"} {
		p.Out.Header.Del(h)
	}
	p.Out.Header.Set("Content-Type", dst.contentType)
}
