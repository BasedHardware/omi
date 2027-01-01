package main

import (
	"bytes"
	"context"
	"errors"
	"io"
	"log/slog"
	"mime/multipart"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"time"
)

// A private listener for the co-located record admission process. Only the
// holder of a sealed, compute-authorized unit has access to this socket.
// No public route, client credentials, storage URLs or caller-selected hosts.
func serveFinish(ctx context.Context, path, upstream string) error {
	endpoint, err := finishEndpoint(upstream)
	if err != nil {
		return err
	}
	if !privateSocketPath(path) {
		return errors.New("finish requires a private socket directory")
	}
	listener, err := (&net.ListenConfig{}).Listen(ctx, "unix", path)
	if err != nil {
		return errors.New("cannot open finish socket")
	}
	// Serve owns and closes the listener, including on shutdown.
	transport := &http.Transport{IdleConnTimeout: 30 * time.Second}
	defer transport.CloseIdleConnections()
	server := &http.Server{Handler: finishHandler(transport, endpoint), ReadTimeout: 5 * time.Second, WriteTimeout: 22 * time.Second, IdleTimeout: 20 * time.Second}
	stop := context.AfterFunc(ctx, func() {
		if err := server.Close(); err != nil {
			slog.Warn("finish listener shutdown failed")
		}
	})
	defer stop()
	if err := server.Serve(listener); !errors.Is(err, http.ErrServerClosed) {
		return errors.New("finish listener failed")
	}
	return nil
}

func privateSocketPath(path string) bool {
	if !filepath.IsAbs(path) || filepath.Clean(path) != path || path == "/" {
		return false
	}
	root, err := os.OpenRoot(filepath.Dir(path))
	if err != nil {
		return false
	}
	dir, statErr := root.Stat(".")
	closeErr := root.Close()
	return statErr == nil && closeErr == nil && dir.Mode().Perm() == 0700
}

// Only the operator's service origin is configurable. The caller supplies audio only.
func finishEndpoint(origin string) (url.URL, error) {
	u, err := url.Parse(origin)
	if err != nil || u.Hostname() == "" || (u.Scheme != "http" && u.Scheme != "https") || u.User != nil ||
		u.RawQuery != "" || u.Fragment != "" || (u.Path != "" && u.Path != "/") {
		return url.URL{}, errors.New("finish requires a fixed GPU service origin")
	}
	return url.URL{Scheme: u.Scheme, Host: u.Host, Path: "/v2/transcribe"}, nil
}

func finishHandler(transport http.RoundTripper, endpoint url.URL) http.Handler {
	slots := make(chan struct{}, 4)
	mux := http.NewServeMux()
	mux.HandleFunc("POST /finish", func(w http.ResponseWriter, r *http.Request) {
		select {
		case slots <- struct{}{}:
			defer func() { <-slots }()
		default:
			w.WriteHeader(http.StatusTooManyRequests)
			return
		}
		const limit = 300*32000 + 44
		if r.ContentLength < 45 || r.ContentLength > limit {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		var body bytes.Buffer
		form := multipart.NewWriter(&body)
		part, err := form.CreateFormFile("file", "audio.wav")
		if err != nil {
			w.WriteHeader(http.StatusInternalServerError)
			return
		}
		n, err := io.Copy(part, io.LimitReader(r.Body, limit+1))
		if err != nil || n != r.ContentLength || form.Close() != nil {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		// Exactly one hop to the configured L4 origin. No redirects or proxy environment.
		ctx, cancel := context.WithTimeout(r.Context(), 15*time.Second)
		defer cancel()
		req := &http.Request{
			Method: http.MethodPost, URL: &endpoint, Header: make(http.Header),
			Body: io.NopCloser(&body), ContentLength: int64(body.Len()),
		}
		req.Header.Set("Content-Type", form.FormDataContentType())
		req.Header.Set("X-Omi-STT-Surface", "finish")
		response, err := transport.RoundTrip(req.WithContext(ctx))
		if err != nil {
			w.WriteHeader(http.StatusBadGateway)
			return
		}
		writeFinishResponse(w, response)
		if closeErr := response.Body.Close(); closeErr != nil {
			slog.Warn("finish response close failed")
		}
	})
	return mux
}

func writeFinishResponse(w http.ResponseWriter, response *http.Response) {
	if response.StatusCode != http.StatusOK {
		w.WriteHeader(http.StatusBadGateway)
		return
	}
	const maxResult = 2 << 20
	data, err := io.ReadAll(io.LimitReader(response.Body, maxResult+1))
	if err != nil || len(data) > maxResult {
		w.WriteHeader(http.StatusBadGateway)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	if _, err := w.Write(data); err != nil {
		slog.Warn("finish response write failed")
	}
}
