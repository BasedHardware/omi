package main

import (
	"errors"
	"log/slog"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Use the direct backend-sync origin from runtime_env.yaml. Sending these
// bytes to the public host would re-enter the same weighted rule.
func syncProxy(mode SelectionMode) *apix.UploadProxy {
	if mode != ModeRoutes {
		return nil
	}
	return &apix.UploadProxy{Candidate: syncCandidate, Scratch: uploadScratch, Handler: &httputil.ReverseProxy{
		Rewrite: func(p *httputil.ProxyRequest) {
			p.Out.URL.Scheme = "https"
			p.Out.URL.Host = "backend-sync-hhibjajaja-uc.a.run.app"
			p.Out.Host = p.Out.URL.Host
			p.Out.URL.Path = "/v2/sync-local-files"
			p.Out.URL.RawPath = ""
			p.Out.URL.RawQuery = p.In.URL.RawQuery
			p.Out.Header.Del("X-Serverless-Authorization")
			if p.In.Method == http.MethodGet {
				p.Out.URL.Path = p.In.URL.Path
				p.Out.URL.RawPath = p.In.URL.RawPath
				return
			}
			rewriteCapture(p)
		},
		ErrorLog:     slog.NewLogLogger(slog.DiscardHandler, slog.LevelError),
		ErrorHandler: apix.UploadUnreachable,
	}}
}

// Unlink before the first byte so a crash cannot leave a recording on disk.
func uploadScratch() (apix.UploadScratch, error) {
	f, err := os.CreateTemp("", "upload-*")
	if err != nil {
		return nil, err
	}
	if err := os.Remove(f.Name()); err != nil {
		return nil, errors.Join(err, f.Close())
	}
	return f, nil
}

// Excluded requests stream directly to Python, including unknown-length
// requests and batches outside Go's processing budget. Python enforces its
// 200 MiB per-part contract without a Go whole-request rejection.
func ordinaryCandidate(r *http.Request) bool {
	if r.ContentLength <= 0 || r.ContentLength > 64<<20 ||
		len(r.Header.Values("Content-Type")) != 1 || r.Header.Get("Content-Encoding") != "" {
		return false
	}
	return ordinaryQuery(r.URL.RawQuery) && ordinaryHeaders(r.Header)
}

func ordinaryQuery(raw string) bool {
	query, err := url.ParseQuery(raw)
	if err != nil {
		return false
	}
	for key, values := range query {
		if len(values) != 1 {
			return false
		}
		switch key {
		case "audio_start_seconds", "audio_end_seconds":
		case "conversation_id":
			id := values[0]
			if id == "" || len(id) > 256 || strings.TrimSpace(id) != id || strings.ContainsAny(id, "/\x00\r\n") {
				return false
			}
		default:
			return false
		}
	}
	return true
}

func ordinaryHeaders(headers http.Header) bool {
	for key, values := range headers {
		if !ordinaryHeader(strings.ToLower(key), values) {
			return false
		}
	}
	return true
}

func ordinaryHeader(k string, values []string) bool {
	switch k {
	case "x-omi-wal-coverage", "x-omi-upload-trace", "x-omi-upload-provenance", "x-omi-upload-measurement-seal-age-ms",
		"x-omi-upload-hold", "x-omi-upload-hold-age-ms", "x-omi-upload-hold-duration-ms", "x-omi-upload-post-release-wait-ms", "x-omi-upload-wal-seal-age-ms":
		return true
	case "x-omi-upload-journal-recovery":
		return len(values) == 1 && values[0] == "fresh"
	case "x-omi-batch-silence-arm":
		return len(values) == 1 && (values[0] == "control" || values[0] == "treatment")
	case "x-omi-device-model", "x-omi-firmware-version", "x-omi-conversation-geolocation":
		return len(values) == 1
	case "x-omi-upload-recovered", "x-omi-phone-first":
		return len(values) == 1 && values[0] == "0"
	}
	return !strings.HasPrefix(k, "x-byok-") && !strings.HasPrefix(k, "x-omi-")
}
